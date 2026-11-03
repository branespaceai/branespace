from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.storage.selection import close_selected_storage, select_core_storage
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetAvailabilityResult,
    ModelEmbeddingTargetPresetCommandConflict,
    ModelEmbeddingTargetPresetCommandError,
    ModelEmbeddingTargetPresetCommandOutcomeUnknown,
    ModelEmbeddingTargetPresetCommandUnavailable,
    ModelEmbeddingTargetPresetDefaultResult,
    ModelEmbeddingTargetPresetQueryError,
    ModelEmbeddingTargetPresetQueryNotFound,
    ModelEmbeddingTargetPresetResult,
    clear_default_model_embedding_target_preset,
    create_model_embedding_target_preset,
    delete_model_embedding_target_preset,
    get_model_embedding_target_preset,
    inspect_model_embedding_target_preset_availability,
    list_model_embedding_target_presets,
    replace_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.model_embedding_target_presets.contracts import (
    ModelEmbeddingTargetPresetDefaultMutationProjection,
    ModelEmbeddingTargetPresetDefaultProjection,
    ModelEmbeddingTargetPresetEndpointConflict,
    ModelEmbeddingTargetPresetEndpointNotFound,
    ModelEmbeddingTargetPresetEndpointOutcomeUnknown,
    ModelEmbeddingTargetPresetEndpointRejected,
    ModelEmbeddingTargetPresetEndpointUnavailable,
    ModelEmbeddingTargetPresetListProjection,
    ModelEmbeddingTargetPresetMutationProjection,
    ModelEmbeddingTargetPresetProjection,
)

LOCAL_OPERATOR_ACTOR_ID = "local.node.operator"


class AppModelEmbeddingTargetPresetEndpoint:
    def __init__(
        self,
        *,
        app_home: Path | None,
        plugin_source_roots: Iterable[str | Path],
        runtime_snapshot: PluginRuntimeLoadingResult | MountedPluginRuntime,
        storage_provider=None,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_snapshot = runtime_snapshot
        self._owned_storage = None
        if storage_provider is None:
            self._owned_storage = select_core_storage(app_home)
            try:
                storage_provider = self._owned_storage.conversation_storage()
            except BaseException as error:
                close_selected_storage(self._owned_storage, error=error)
                raise
        self._storage_provider = storage_provider

    def close(self):
        if self._owned_storage is not None:
            self._owned_storage.close()

    def __enter__(self):
        return self

    def __exit__(self, kind, error, traceback):
        close_selected_storage(self, error=error)

    def list_presets(
        self,
        *,
        limit: int,
        after_preset_id: str | None,
    ) -> ModelEmbeddingTargetPresetListProjection:
        try:
            result = list_model_embedding_target_presets(
                home=self._app_home,
                storage_provider=self._storage_provider,
                limit=limit,
                after_preset_id=after_preset_id,
            )
        except ModelEmbeddingTargetPresetQueryError:
            raise ModelEmbeddingTargetPresetEndpointUnavailable(
                "embedding preset registry is unavailable."
            ) from None
        return ModelEmbeddingTargetPresetListProjection(
            family=result.family,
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
    ) -> ModelEmbeddingTargetPresetProjection:
        try:
            result = get_model_embedding_target_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
                preset_id=preset_id,
            )
        except ModelEmbeddingTargetPresetQueryNotFound:
            raise ModelEmbeddingTargetPresetEndpointNotFound(
                "embedding preset was not found."
            ) from None
        except ModelEmbeddingTargetPresetQueryError:
            raise ModelEmbeddingTargetPresetEndpointUnavailable(
                "embedding preset registry is unavailable."
            ) from None
        return self._preset_projection(result)

    def create_preset(
        self,
        *,
        display_name: str,
        embedding_provider_id: str,
        embedding_provider_plugin_id: str,
        embedding_model_id: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection:
        return self._run_mutation(
            lambda: create_model_embedding_target_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
                display_name=display_name,
                embedding_provider_id=embedding_provider_id,
                embedding_provider_plugin_id=embedding_provider_plugin_id,
                embedding_model_id=embedding_model_id,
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
        embedding_provider_id: str,
        embedding_provider_plugin_id: str,
        embedding_model_id: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection:
        return self._run_mutation(
            lambda: replace_model_embedding_target_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
                preset_id=preset_id,
                expected_revision=expected_revision,
                display_name=display_name,
                embedding_provider_id=embedding_provider_id,
                embedding_provider_plugin_id=embedding_provider_plugin_id,
                embedding_model_id=embedding_model_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def delete_preset(
        self,
        *,
        preset_id: str,
        expected_revision: str,
    ) -> ModelEmbeddingTargetPresetMutationProjection:
        return self._run_mutation(
            lambda: delete_model_embedding_target_preset(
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
    ) -> ModelEmbeddingTargetPresetDefaultMutationProjection:
        return self._run_default_mutation(
            lambda: set_default_model_embedding_target_preset(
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
    ) -> ModelEmbeddingTargetPresetDefaultMutationProjection:
        return self._run_default_mutation(
            lambda: clear_default_model_embedding_target_preset(
                home=self._app_home,
                storage_provider=self._storage_provider,
                expected_preset_id=expected_preset_id,
                expected_preset_revision=expected_preset_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                actor_id=LOCAL_OPERATOR_ACTOR_ID,
            )
        )

    def _run_mutation(
        self,
        operation,
    ) -> ModelEmbeddingTargetPresetMutationProjection:
        try:
            result = operation()
        except ModelEmbeddingTargetPresetCommandOutcomeUnknown:
            raise ModelEmbeddingTargetPresetEndpointOutcomeUnknown(
                "embedding preset outcome is unknown; refetch before another command."
            ) from None
        except ModelEmbeddingTargetPresetCommandConflict:
            raise ModelEmbeddingTargetPresetEndpointConflict(
                "embedding preset revision conflict."
            ) from None
        except ModelEmbeddingTargetPresetCommandUnavailable:
            raise ModelEmbeddingTargetPresetEndpointUnavailable(
                "embedding preset service is unavailable."
            ) from None
        except ModelEmbeddingTargetPresetCommandError:
            raise ModelEmbeddingTargetPresetEndpointRejected(
                "embedding preset command was rejected."
            ) from None
        return ModelEmbeddingTargetPresetMutationProjection(
            preset=self._preset_projection(result.preset),
            changed=result.changed,
        )

    def _run_default_mutation(
        self,
        operation,
    ) -> ModelEmbeddingTargetPresetDefaultMutationProjection:
        try:
            result = operation()
        except ModelEmbeddingTargetPresetCommandOutcomeUnknown:
            raise ModelEmbeddingTargetPresetEndpointOutcomeUnknown(
                "embedding preset default outcome is unknown; refetch before another command."
            ) from None
        except ModelEmbeddingTargetPresetCommandConflict:
            raise ModelEmbeddingTargetPresetEndpointConflict(
                "embedding preset default revision conflict."
            ) from None
        except ModelEmbeddingTargetPresetCommandUnavailable:
            raise ModelEmbeddingTargetPresetEndpointUnavailable(
                "embedding preset service is unavailable."
            ) from None
        except ModelEmbeddingTargetPresetCommandError:
            raise ModelEmbeddingTargetPresetEndpointRejected(
                "embedding preset default command was rejected."
            ) from None
        return ModelEmbeddingTargetPresetDefaultMutationProjection(
            default=_default_projection(result.default),
            changed=result.changed,
        )

    def _preset_projection(
        self,
        result: ModelEmbeddingTargetPresetResult,
    ) -> ModelEmbeddingTargetPresetProjection:
        availability = inspect_model_embedding_target_preset_availability(
            result,
            home=self._app_home,
            storage_provider=self._storage_provider,
            plugin_source_roots=self._plugin_source_roots,
            runtime_snapshot=current_runtime_loading_result(self._runtime_snapshot),
        )
        return _preset_projection(result, availability)


def _preset_projection(
    result: ModelEmbeddingTargetPresetResult,
    availability: ModelEmbeddingTargetPresetAvailabilityResult,
) -> ModelEmbeddingTargetPresetProjection:
    return ModelEmbeddingTargetPresetProjection(
        family=result.family,
        preset_id=result.preset_id,
        display_name=result.display_name,
        embedding_provider_id=result.embedding_provider_id,
        embedding_provider_plugin_id=result.embedding_provider_plugin_id,
        embedding_model_id=result.embedding_model_id,
        revision=result.revision,
        status=result.status,
        created_at=result.created_at,
        updated_at=result.updated_at,
        deleted_at=result.deleted_at,
        availability=availability.state,
        availability_reason=availability.reason,
        resolved_vector_space_digest=availability.resolved_vector_space_digest,
    )


def _default_projection(
    result: ModelEmbeddingTargetPresetDefaultResult | None,
) -> ModelEmbeddingTargetPresetDefaultProjection | None:
    if result is None:
        return None
    return ModelEmbeddingTargetPresetDefaultProjection(
        preset_id=result.preset_id,
        preset_revision=result.preset_revision,
        set_at=result.set_at,
    )
