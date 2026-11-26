from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetAvailabilityResult,
    AgentRunCompositionPresetCommandConflict,
    AgentRunCompositionPresetCommandError,
    AgentRunCompositionPresetCommandOutcomeUnknown,
    AgentRunCompositionPresetCommandUnavailable,
    AgentRunCompositionPresetDefaultResult,
    AgentRunCompositionPresetQueryError,
    AgentRunCompositionPresetQueryNotFound,
    AgentRunCompositionPresetResult,
    clear_default_agent_run_composition_preset,
    create_agent_run_composition_preset,
    delete_agent_run_composition_preset,
    get_agent_run_composition_preset,
    inspect_agent_run_composition_preset_availability,
    list_agent_run_composition_presets,
    replace_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.agents.agent_run_composition_presets.contracts import (
    AgentRunCompositionPresetDefaultMutationProjection,
    AgentRunCompositionPresetDefaultProjection,
    AgentRunCompositionPresetEndpointConflict,
    AgentRunCompositionPresetEndpointNotFound,
    AgentRunCompositionPresetEndpointOutcomeUnknown,
    AgentRunCompositionPresetEndpointRejected,
    AgentRunCompositionPresetEndpointUnavailable,
    AgentRunCompositionPresetListProjection,
    AgentRunCompositionPresetMutationProjection,
    AgentRunCompositionPresetProjection,
)

LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"


class AppAgentRunCompositionPresetEndpoint:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_snapshot = runtime_snapshot

    def get_reasoning_effort(self, family, profile_id, revision):
        from branespace.app.services.agents.composition_presets.reasoning import inspect_preference

        return self._reasoning(inspect_preference, family, profile_id, revision)

    def set_reasoning_effort(self, family, profile_id, revision, expected, effort):
        from branespace.app.services.agents.composition_presets.reasoning import save_preference

        return self._reasoning(
            save_preference,
            family,
            profile_id,
            revision,
            expected,
            effort,
            actor=LOCAL_OPERATOR_ACTOR_ID,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )

    def _reasoning(self, operation, *args, **kwargs):
        from branespace.app.services.agents.composition_presets.reasoning import (
            ReasoningPreferenceConflict,
            ReasoningProfileMissing,
        )

        try:
            return operation(self._app_home, *args, **kwargs)
        except ReasoningProfileMissing:
            raise AgentRunCompositionPresetEndpointNotFound("Profile unavailable.") from None
        except ReasoningPreferenceConflict:
            raise AgentRunCompositionPresetEndpointConflict("Profile preference changed.") from None
        except Exception:
            raise AgentRunCompositionPresetEndpointUnavailable(
                "Profile preference unavailable."
            ) from None

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> AgentRunCompositionPresetListProjection:
        try:
            result = list_agent_run_composition_presets(
                home=self._app_home,
                limit=limit,
                after_preset_id=after_preset_id,
            )
        except AgentRunCompositionPresetQueryError:
            raise AgentRunCompositionPresetEndpointUnavailable(
                "composition preset registry is unavailable."
            ) from None
        return AgentRunCompositionPresetListProjection(
            family=result.family,
            execution_profile=result.execution_profile,
            limit=result.limit,
            returned_count=result.returned_count,
            next_after_preset_id=result.next_after_preset_id,
            default=_default_projection(result.default),
            presets=tuple(self._preset_projection(preset) for preset in result.presets),
        )

    def get_preset(self, *, preset_id: str) -> AgentRunCompositionPresetProjection:
        try:
            result = get_agent_run_composition_preset(
                home=self._app_home,
                preset_id=preset_id,
            )
        except AgentRunCompositionPresetQueryNotFound:
            raise AgentRunCompositionPresetEndpointNotFound(
                "composition preset was not found."
            ) from None
        except AgentRunCompositionPresetQueryError:
            raise AgentRunCompositionPresetEndpointUnavailable(
                "composition preset registry is unavailable."
            ) from None
        return self._preset_projection(result)

    def create_preset(
        self,
        *,
        display_name: str,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_id: str,
        compaction_provider_id: str | None = None,
        compaction_provider_plugin_id: str | None = None,
    ) -> AgentRunCompositionPresetMutationProjection:
        return self._run_mutation(
            lambda: create_agent_run_composition_preset(
                home=self._app_home,
                display_name=display_name,
                agent_provider_id=agent_provider_id,
                agent_provider_plugin_id=agent_provider_plugin_id,
                model_provider_id=model_provider_id,
                model_provider_plugin_id=model_provider_plugin_id,
                model_id=model_id,
                compaction_provider_id=compaction_provider_id,
                compaction_provider_plugin_id=compaction_provider_plugin_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def replace_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        display_name: str,
        agent_provider_id: str,
        agent_provider_plugin_id: str,
        model_provider_id: str,
        model_provider_plugin_id: str,
        model_id: str,
        compaction_provider_id: str | None = None,
        compaction_provider_plugin_id: str | None = None,
    ) -> AgentRunCompositionPresetMutationProjection:
        return self._run_mutation(
            lambda: replace_agent_run_composition_preset(
                home=self._app_home,
                preset_id=preset_id,
                expected_revision=expected_revision,
                display_name=display_name,
                agent_provider_id=agent_provider_id,
                agent_provider_plugin_id=agent_provider_plugin_id,
                model_provider_id=model_provider_id,
                model_provider_plugin_id=model_provider_plugin_id,
                model_id=model_id,
                compaction_provider_id=compaction_provider_id,
                compaction_provider_plugin_id=compaction_provider_plugin_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> AgentRunCompositionPresetMutationProjection:
        return self._run_mutation(
            lambda: delete_agent_run_composition_preset(
                home=self._app_home,
                preset_id=preset_id,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def set_default(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> AgentRunCompositionPresetDefaultMutationProjection:
        return self._run_default_mutation(
            lambda: set_default_agent_run_composition_preset(
                home=self._app_home,
                preset_id=preset_id,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def clear_default(
        self,
        *,
        expected_preset_id: str | None,
        expected_preset_revision: str | None,
    ) -> AgentRunCompositionPresetDefaultMutationProjection:
        return self._run_default_mutation(
            lambda: clear_default_agent_run_composition_preset(
                home=self._app_home,
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def _run_mutation(self, operation) -> AgentRunCompositionPresetMutationProjection:
        try:
            result = operation()
        except AgentRunCompositionPresetCommandOutcomeUnknown:
            raise AgentRunCompositionPresetEndpointOutcomeUnknown(
                "composition preset outcome is unknown; refetch before another command."
            ) from None
        except AgentRunCompositionPresetCommandConflict:
            raise AgentRunCompositionPresetEndpointConflict(
                "composition preset revision conflict."
            ) from None
        except AgentRunCompositionPresetCommandUnavailable:
            raise AgentRunCompositionPresetEndpointUnavailable(
                "composition preset service is unavailable."
            ) from None
        except AgentRunCompositionPresetCommandError:
            raise AgentRunCompositionPresetEndpointRejected(
                "composition preset command was rejected."
            ) from None
        return AgentRunCompositionPresetMutationProjection(
            preset=self._preset_projection(result.preset),
            changed=result.changed,
        )

    def _run_default_mutation(
        self,
        operation,
    ) -> AgentRunCompositionPresetDefaultMutationProjection:
        try:
            result = operation()
        except AgentRunCompositionPresetCommandOutcomeUnknown:
            raise AgentRunCompositionPresetEndpointOutcomeUnknown(
                "composition preset default outcome is unknown; refetch before another command."
            ) from None
        except AgentRunCompositionPresetCommandConflict:
            raise AgentRunCompositionPresetEndpointConflict(
                "composition preset default revision conflict."
            ) from None
        except AgentRunCompositionPresetCommandUnavailable:
            raise AgentRunCompositionPresetEndpointUnavailable(
                "composition preset service is unavailable."
            ) from None
        except AgentRunCompositionPresetCommandError:
            raise AgentRunCompositionPresetEndpointRejected(
                "composition preset default command was rejected."
            ) from None
        return AgentRunCompositionPresetDefaultMutationProjection(
            default=_default_projection(result.default),
            changed=result.changed,
        )

    def _preset_projection(
        self,
        result: AgentRunCompositionPresetResult,
    ) -> AgentRunCompositionPresetProjection:
        availability = inspect_agent_run_composition_preset_availability(
            result,
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            runtime_snapshot=current_runtime_loading_result(self._runtime_snapshot),
        )
        return _preset_projection(result, availability)


def _preset_projection(
    result: AgentRunCompositionPresetResult,
    availability: AgentRunCompositionPresetAvailabilityResult,
) -> AgentRunCompositionPresetProjection:
    return AgentRunCompositionPresetProjection(
        family=result.family,
        execution_profile=result.execution_profile,
        preset_id=result.preset_id,
        display_name=result.display_name,
        agent_provider_id=result.agent_provider_id,
        agent_provider_plugin_id=result.agent_provider_plugin_id,
        model_provider_id=result.model_provider_id,
        model_provider_plugin_id=result.model_provider_plugin_id,
        model_id=result.model_id,
        compaction_provider_id=result.compaction_provider_id,
        compaction_provider_plugin_id=result.compaction_provider_plugin_id,
        revision=result.revision,
        status=result.status,
        created_at=result.created_at,
        updated_at=result.updated_at,
        deleted_at=result.deleted_at,
        availability=availability.state,
        availability_reason=availability.reason,
        supports_image_input=availability.supports_image_input,
    )


def _default_projection(
    result: AgentRunCompositionPresetDefaultResult | None,
) -> AgentRunCompositionPresetDefaultProjection | None:
    if result is None:
        return None
    return AgentRunCompositionPresetDefaultProjection(
        preset_id=result.preset_id,
        preset_revision=result.preset_revision,
        set_at=result.set_at,
    )
