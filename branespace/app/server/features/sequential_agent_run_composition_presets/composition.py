from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.app.services.sequential_agent_run_composition_presets import (
    SequentialAgentRunCompositionPresetAvailabilityResult,
    SequentialAgentRunCompositionPresetCommandConflict,
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
    SequentialAgentRunCompositionPresetCommandUnavailable,
    SequentialAgentRunCompositionPresetDefaultResult,
    SequentialAgentRunCompositionPresetQueryError,
    SequentialAgentRunCompositionPresetQueryNotFound,
    SequentialAgentRunCompositionPresetResult,
    clear_default_sequential_agent_run_composition_preset,
    create_sequential_agent_run_composition_preset_v3,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    inspect_sequential_agent_run_composition_preset_availability,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_v3,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.sequential_agent_run_composition_presets.contracts import (
    SequentialAgentRunCompositionPresetDefaultMutationProjection,
    SequentialAgentRunCompositionPresetDefaultProjection,
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointNotFound,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
    SequentialAgentRunCompositionPresetEndpointRejected,
    SequentialAgentRunCompositionPresetEndpointUnavailable,
    SequentialAgentRunCompositionPresetListProjection,
    SequentialAgentRunCompositionPresetMutationProjection,
    SequentialAgentRunCompositionPresetProjection,
)

LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"


class AppSequentialAgentRunCompositionPresetEndpoint:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        mounted_runtime: MountedPluginRuntime,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._mounted_runtime = mounted_runtime

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> SequentialAgentRunCompositionPresetListProjection:
        try:
            result = list_sequential_agent_run_composition_presets(
                home=self._app_home,
                limit=limit,
                after_preset_id=after_preset_id,
            )
        except SequentialAgentRunCompositionPresetQueryError:
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset registry is unavailable."
            ) from None
        return SequentialAgentRunCompositionPresetListProjection(
            family=result.family,
            execution_profile=result.execution_profile,
            limit=result.limit,
            returned_count=result.returned_count,
            next_after_preset_id=result.next_after_preset_id,
            default=_default_projection(result.default),
            presets=tuple(self._preset_projection(preset) for preset in result.presets),
        )

    def get_preset(
        self,
        *,
        preset_id: str,
    ) -> SequentialAgentRunCompositionPresetProjection:
        try:
            result = get_sequential_agent_run_composition_preset(
                home=self._app_home,
                preset_id=preset_id,
            )
        except SequentialAgentRunCompositionPresetQueryNotFound:
            raise SequentialAgentRunCompositionPresetEndpointNotFound(
                "sequential composition preset was not found."
            ) from None
        except SequentialAgentRunCompositionPresetQueryError:
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset registry is unavailable."
            ) from None
        return self._preset_projection(result)

    def create_preset(self, **document: object):
        return self._mutation(
            lambda: create_sequential_agent_run_composition_preset_v3(
                home=self._app_home,
                **document,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def replace_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
        **document: object,
    ):
        return self._mutation(
            lambda: replace_sequential_agent_run_composition_preset_v3(
                home=self._app_home,
                preset_id=preset_id,
                expected_revision=expected_revision,
                **document,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> SequentialAgentRunCompositionPresetMutationProjection:
        return self._mutation(
            lambda: delete_sequential_agent_run_composition_preset(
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
    ) -> SequentialAgentRunCompositionPresetDefaultMutationProjection:
        return self._default_mutation(
            lambda: set_default_sequential_agent_run_composition_preset(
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
    ) -> SequentialAgentRunCompositionPresetDefaultMutationProjection:
        return self._default_mutation(
            lambda: clear_default_sequential_agent_run_composition_preset(
                home=self._app_home,
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def _mutation(self, operation) -> SequentialAgentRunCompositionPresetMutationProjection:
        try:
            result = operation()
        except SequentialAgentRunCompositionPresetCommandConflict:
            raise SequentialAgentRunCompositionPresetEndpointConflict(
                "sequential composition preset revision conflict."
            ) from None
        except SequentialAgentRunCompositionPresetCommandOutcomeUnknown:
            raise SequentialAgentRunCompositionPresetEndpointOutcomeUnknown(
                "sequential composition preset outcome is unknown."
            ) from None
        except SequentialAgentRunCompositionPresetCommandUnavailable:
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset service is unavailable."
            ) from None
        except SequentialAgentRunCompositionPresetCommandError:
            raise SequentialAgentRunCompositionPresetEndpointRejected(
                "sequential composition preset command was rejected."
            ) from None
        return SequentialAgentRunCompositionPresetMutationProjection(
            preset=self._preset_projection(result.preset),
            changed=result.changed,
        )

    def _default_mutation(
        self,
        operation,
    ) -> SequentialAgentRunCompositionPresetDefaultMutationProjection:
        try:
            result = operation()
        except SequentialAgentRunCompositionPresetCommandConflict:
            raise SequentialAgentRunCompositionPresetEndpointConflict(
                "sequential composition preset default revision conflict."
            ) from None
        except SequentialAgentRunCompositionPresetCommandOutcomeUnknown:
            raise SequentialAgentRunCompositionPresetEndpointOutcomeUnknown(
                "sequential composition preset default outcome is unknown."
            ) from None
        except SequentialAgentRunCompositionPresetCommandUnavailable:
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset service is unavailable."
            ) from None
        except SequentialAgentRunCompositionPresetCommandError:
            raise SequentialAgentRunCompositionPresetEndpointRejected(
                "sequential composition preset default command was rejected."
            ) from None
        return SequentialAgentRunCompositionPresetDefaultMutationProjection(
            default=_default_projection(result.default),
            changed=result.changed,
        )

    def _preset_projection(
        self,
        result: SequentialAgentRunCompositionPresetResult,
    ) -> SequentialAgentRunCompositionPresetProjection:
        availability = inspect_sequential_agent_run_composition_preset_availability(
            result,
            home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
        )
        return _preset_projection(result, availability)


def _preset_projection(
    result: SequentialAgentRunCompositionPresetResult,
    availability: SequentialAgentRunCompositionPresetAvailabilityResult,
) -> SequentialAgentRunCompositionPresetProjection:
    return SequentialAgentRunCompositionPresetProjection(
        family=result.family,
        execution_profile=result.execution_profile,
        preset_id=result.preset_id,
        display_name=result.display_name,
        agent_provider_id=result.agent_provider_id,
        agent_provider_plugin_id=result.agent_provider_plugin_id,
        model_provider_id=result.model_provider_id,
        model_provider_plugin_id=result.model_provider_plugin_id,
        model_id=result.model_id,
        memory_mode=result.memory_mode,
        memory_plugin_id=result.memory_plugin_id,
        memory_recall_provider_id=result.memory_recall_provider_id,
        memory_observe_provider_id=result.memory_observe_provider_id,
        memory_scope_id=result.memory_scope_id,
        computer_resource_reference=result.computer_resource_reference,
        revision=result.revision,
        status=result.status,
        created_at=result.created_at,
        updated_at=result.updated_at,
        deleted_at=result.deleted_at,
        availability=availability.state,
        availability_reason=availability.reason,
        image_generation_provider_id=getattr(
            result,
            "image_generation_provider_id",
            None,
        ),
        image_generation_provider_plugin_id=getattr(
            result,
            "image_generation_provider_plugin_id",
            None,
        ),
        image_generation_model_id=getattr(
            result,
            "image_generation_model_id",
            None,
        ),
        web_search_provider_id=getattr(result, "web_search_provider_id", None),
        web_search_provider_plugin_id=getattr(
            result,
            "web_search_provider_plugin_id",
            None,
        ),
        web_search_model_id=getattr(result, "web_search_model_id", None),
    )


def _default_projection(
    result: SequentialAgentRunCompositionPresetDefaultResult | None,
) -> SequentialAgentRunCompositionPresetDefaultProjection | None:
    if result is None:
        return None
    return SequentialAgentRunCompositionPresetDefaultProjection(
        preset_id=result.preset_id,
        preset_revision=result.preset_revision,
        set_at=result.set_at,
    )
