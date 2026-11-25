from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.storage.selection import close_selected_storage
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetAvailabilityResult,
    SequentialAgentRunCompositionPresetCommandConflict,
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
    SequentialAgentRunCompositionPresetCommandUnavailable,
    SequentialAgentRunCompositionPresetDefaultResult,
    SequentialAgentRunCompositionPresetQueryError,
    SequentialAgentRunCompositionPresetQueryNotFound,
    SequentialAgentRunCompositionPresetResult,
    SequentialAgentRunCompositionPresetResultV5,
    clear_default_sequential_agent_run_composition_preset,
    create_sequential_agent_run_composition_preset_v5,
    delete_sequential_agent_run_composition_preset,
    get_sequential_agent_run_composition_preset,
    inspect_sequential_agent_run_composition_preset_availability,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_family_v5,
    replace_sequential_agent_run_composition_preset_v5,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.agents.sequential_presets.storage import (
    select_sequential_profile_storage,
)
from branespace.app.services.computer_executions.direct.queries import (
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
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
        storage_provider=None,
        storage_context=None,
    ) -> None:
        self._app_home = app_home
        if storage_context is not None and storage_provider is not None:
            raise ValueError("Profile storage composition is ambiguous.")
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._owns_storage_context = storage_context is None
        self._storage_context = (
            select_sequential_profile_storage(app_home, storage_provider)
            if storage_context is None
            else storage_context
        )
        self._storage_provider = self._storage_context.provider
        self._mounted_runtime = mounted_runtime

    def close(self):
        if self._owns_storage_context:
            self._storage_context.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> SequentialAgentRunCompositionPresetListProjection:
        try:
            result = list_sequential_agent_run_composition_presets(
                home=self._app_home,
                storage_provider=self._storage_provider,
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
                storage_provider=self._storage_provider,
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
        selection_id = self._current_computer_selection_id(document)
        return self._mutation(
            lambda: create_sequential_agent_run_composition_preset_v5(
                home=self._app_home,
                storage_provider=self._storage_provider,
                **_selection_document(document, selection_id=selection_id),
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
        current_family = self._current_family(preset_id)
        selection_id = self._current_computer_selection_id(document)
        replace = (
            replace_sequential_agent_run_composition_preset_family_v5
            if current_family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
            else replace_sequential_agent_run_composition_preset_v5
        )
        return self._mutation(
            lambda: replace(
                home=self._app_home,
                storage_provider=self._storage_provider,
                preset_id=preset_id,
                expected_revision=expected_revision,
                **_selection_document(document, selection_id=selection_id),
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def _current_family(self, preset_id: str) -> str:
        try:
            return get_sequential_agent_run_composition_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
                preset_id=preset_id,
            ).family
        except SequentialAgentRunCompositionPresetQueryNotFound:
            raise SequentialAgentRunCompositionPresetEndpointNotFound(
                "sequential composition preset was not found."
            ) from None
        except SequentialAgentRunCompositionPresetQueryError:
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset registry is unavailable."
            ) from None

    def _current_computer_selection_id(
        self,
        document: dict[str, object],
    ) -> ComputerSelectionId:
        resource_reference = document.get("computer_resource_reference")
        if type(resource_reference) is not str:
            raise SequentialAgentRunCompositionPresetEndpointRejected(
                "sequential composition preset computer resource was rejected."
            )
        try:
            quarantine_ids = durable_quarantined_computer_resource_lock_ids(
                home=self._app_home, storage_provider=self._storage_provider
            )
            return self._mounted_runtime.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=resource_reference,
                durable_quarantined_physical_resource_lock_ids=quarantine_ids,
            )
        except (
            ComputerExecutionQueryUnavailableError,
            PluginRuntimeOperationScopeUnavailable,
        ):
            raise SequentialAgentRunCompositionPresetEndpointUnavailable(
                "sequential composition preset computer resource is unavailable."
            ) from None
        except (
            ComputerResourceBindingValidationError,
            MountedComputerResourcesUnavailable,
        ):
            raise SequentialAgentRunCompositionPresetEndpointRejected(
                "sequential composition preset computer resource was rejected."
            ) from None

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> SequentialAgentRunCompositionPresetMutationProjection:
        return self._mutation(
            lambda: delete_sequential_agent_run_composition_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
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
                storage_provider=self._storage_provider,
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
                storage_provider=self._storage_provider,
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
        result: SequentialAgentRunCompositionPresetResult
        | SequentialAgentRunCompositionPresetResultV5,
    ) -> SequentialAgentRunCompositionPresetProjection:
        availability = inspect_sequential_agent_run_composition_preset_availability(
            result,
            home=self._app_home,
            storage_context=self._storage_context,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
        )
        return _preset_projection(result, availability)


def _preset_projection(
    result: SequentialAgentRunCompositionPresetResult | SequentialAgentRunCompositionPresetResultV5,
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
        compaction_provider_id=result.compaction_provider_id,
        compaction_provider_plugin_id=result.compaction_provider_plugin_id,
        memory_mode=result.memory_mode,
        memory_plugin_id=result.memory_plugin_id,
        memory_recall_provider_id=result.memory_recall_provider_id,
        memory_observe_provider_id=result.memory_observe_provider_id,
        memory_scope_id=result.memory_scope_id,
        computer_resource_reference=getattr(result, "computer_resource_reference", None),
        computer_selection_id=getattr(result, "computer_selection_id", None),
        revision=result.revision,
        status=result.status,
        created_at=result.created_at,
        updated_at=result.updated_at,
        deleted_at=result.deleted_at,
        availability=availability.state,
        availability_reason=availability.reason,
        supports_image_input=availability.supports_image_input,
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


def _selection_document(
    document: dict[str, object],
    *,
    selection_id: ComputerSelectionId,
) -> dict[str, object]:
    selected = dict(document)
    selected.pop("computer_resource_reference", None)
    selected["computer_selection_id"] = selection_id
    return selected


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
