"""Compose the same profile commands behind an authenticated local surface."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from branespace.app.server.features.governance.connections.remote_tools import AppRemoteToolEndpoint
from branespace.app.services.agents.sequential_presets.dtos import (
    SequentialAgentRunCompositionPresetAvailabilityResult,
)
from branespace.app.services.agents.sequential_presets.function_tools import (
    FunctionToolPresetConflict,
    FunctionToolPresetConnectionReviewRequired,
    FunctionToolPresetError,
    FunctionToolPresetNotFound,
    FunctionToolPresetOutcomeUnknown,
    FunctionToolPresetService,
    FunctionToolPresetUnavailable,
)
from branespace.app.services.agents.tools.preparation.selection import (
    saved_tool_connection_ids,
    tool_selection_metadata,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointConnectionReviewRequired,
    SequentialAgentRunCompositionPresetEndpointNotFound,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
    SequentialAgentRunCompositionPresetEndpointRejected,
    SequentialAgentRunCompositionPresetEndpointUnavailable,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_contracts import (
    FunctionToolAgentChoiceProjection,
    FunctionToolCompositionChoicesProjection,
    FunctionToolComputerChoiceProjection,
    FunctionToolDependentProfileProjection,
    FunctionToolDependentSelectionProjection,
    FunctionToolGrantKeyProjection,
    FunctionToolLeafDependentsProjection,
    FunctionToolModelChoiceProjection,
    FunctionToolOptionProjection,
    FunctionToolOptionsProjection,
    FunctionToolPresetListProjection,
    FunctionToolPresetMutationProjection,
    FunctionToolPresetProjection,
    FunctionToolSelectionProjection,
)

from .composition import AppSequentialAgentRunCompositionPresetEndpoint, _preset_projection
from .function_tool_grants import AppFunctionToolGrantReviews


def compose_preset_endpoints(
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    *,
    expected_history,
    presenter_registry=None,
    shell_origin=None,
    storage_context=None,
) -> tuple[AppSequentialAgentRunCompositionPresetEndpoint, AppFunctionToolPresetEndpoint]:
    """Keep the legacy and opt-in surfaces on the same explicitly mounted host."""
    options = dict(
        app_home=app_home, plugin_source_roots=plugin_source_roots, mounted_runtime=mounted_runtime
    )
    return AppSequentialAgentRunCompositionPresetEndpoint(
        **options, storage_context=storage_context
    ), AppFunctionToolPresetEndpoint(
        **options,
        presenter_registry=presenter_registry,
        shell_origin=shell_origin,
        storage_provider=None if storage_context is None else storage_context.provider,
        expected_history=expected_history,
    )


class AppFunctionToolPresetEndpoint:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime | None = None,
        presenter_registry=None,
        shell_origin=None,
        storage_provider,
        expected_history=None,
    ) -> None:
        self._home = app_home
        self._storage_provider = storage_provider
        self.remote_tools = (
            AppRemoteToolEndpoint(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                presenter_registry=presenter_registry,
                storage_provider=storage_provider,
            )
            if type(mounted_runtime) is MountedPluginRuntime
            else None
        )
        self._service = FunctionToolPresetService(
            home=app_home,
            storage_provider=storage_provider,
            expected_history=expected_history,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            remote_catalog=None if self.remote_tools is None else self.remote_tools.catalog,
        )

        self.grants = AppFunctionToolGrantReviews(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            remote_catalog=None if self.remote_tools is None else self.remote_tools.catalog,
            presenter_registry=presenter_registry,
            shell_origin=shell_origin,
        )

    def inspect_access_status(self, **query):
        return self.grants.inspect_access_status(**query)

    def inspect_grant_requirements(self, **query):
        return self.grants.inspect_grant_requirements(**query)

    def authorize_grant_requirements(self, **command):
        return self.grants.authorize_grant_requirements(**command)

    def revoke_grant_requirement(self, **command):
        return self.grants.revoke_grant_requirement(**command)

    def composition_choices(self, *, execution_profile: str):
        with _endpoint_errors():
            result = self._service.composition_choices(execution_profile=execution_profile)
            return FunctionToolCompositionChoicesProjection(
                execution_profile=result.execution_profile,
                host_generation_id=result.host_generation_id,
                agent_options=tuple(
                    FunctionToolAgentChoiceProjection(**asdict(item))
                    for item in result.agent_options
                ),
                model_options=tuple(
                    FunctionToolModelChoiceProjection(**asdict(item))
                    for item in result.model_options
                ),
                computer_options=tuple(
                    FunctionToolComputerChoiceProjection(**asdict(item))
                    for item in result.computer_options
                ),
            )

    def leaf_dependents(self, **query) -> FunctionToolLeafDependentsProjection:
        with _endpoint_errors():
            result = self._service.leaf_dependents(**query)
            page = result.page
            return FunctionToolLeafDependentsProjection(
                preset_id=result.preset_id,
                preset_revision=result.preset_revision,
                preset_status=result.preset_status,
                tool_binding_id=result.tool_binding_id,
                grant=FunctionToolGrantKeyProjection(
                    **(
                        asdict(page.grant)
                        | {
                            "risk_class": page.grant.risk_class.value,
                        }
                    )
                ),
                profiles=tuple(
                    FunctionToolDependentProfileProjection(
                        preset_id=item.preset_id,
                        preset_revision=item.preset_revision,
                        display_name=item.display_name,
                        selections=tuple(
                            FunctionToolDependentSelectionProjection(**asdict(tool))
                            for tool in item.selections
                        ),
                    )
                    for item in page.profiles
                ),
                limit=page.limit,
                examined_profile_count=page.examined_profile_count,
                next_after_preset_id=page.next_after_preset_id,
                coverage=page.coverage,
                other_paths_may_depend=page.other_paths_may_depend,
            )

    def tool_options(self, **query) -> FunctionToolOptionsProjection:
        with _endpoint_errors():
            result = self._service.tool_options(**query)
            values = asdict(result)
            values["options"] = tuple(
                FunctionToolOptionProjection(**asdict(option)) for option in result.options
            )
            return FunctionToolOptionsProjection(**values)

    def list_presets(
        self, *, limit: int, after_preset_id: str | None
    ) -> FunctionToolPresetListProjection:
        with _endpoint_errors():
            result = self._service.list(limit=limit, after_preset_id=after_preset_id)
            return FunctionToolPresetListProjection(
                presets=tuple(self._projection(preset) for preset in result.presets),
                limit=result.limit,
                returned_count=result.returned_count,
                next_after_preset_id=result.next_after_preset_id,
            )

    def get_preset(self, *, preset_id: str) -> FunctionToolPresetProjection:
        with _endpoint_errors():
            result, connections, renewable = self._service.inspect_with_connections(preset_id)
            return _projection(result, connection_ids=connections, renewable=renewable)

    def create_preset(self, **values) -> FunctionToolPresetMutationProjection:
        with _endpoint_errors():
            return self._mutation(self._service.create(**values, command_origin="local.http"))

    def replace_preset(self, **values) -> FunctionToolPresetMutationProjection:
        with _endpoint_errors():
            return self._mutation(self._service.replace(**values, command_origin="local.http"))

    def delete_preset(self, **values) -> FunctionToolPresetMutationProjection:
        with _endpoint_errors():
            return self._mutation(self._service.delete(**values, command_origin="local.http"))

    def _projection(self, result):
        return _projection(
            result,
            connection_ids=saved_tool_connection_ids(
                home=self._home,
                bindings=result.function_tool_bindings,
                storage_provider=self._storage_provider,
            ),
        )

    def _mutation(self, result):
        return FunctionToolPresetMutationProjection(
            preset=self._projection(result.preset), changed=result.changed
        )

    def close(self) -> None:
        try:
            self.grants.close()
        finally:
            try:
                self._service.close()
            finally:
                if self.remote_tools is not None:
                    self.remote_tools.close()


def _projection(result, *, connection_ids, renewable=None) -> FunctionToolPresetProjection:
    # Run readiness is a separate admission boundary. Saving or listing intent
    # does not establish readiness for a particular presenter's Run limits.
    base = _preset_projection(
        result,
        SequentialAgentRunCompositionPresetAvailabilityResult(
            "unavailable" if result.status == "deleted" else "indeterminate",
            "preset_deleted" if result.status == "deleted" else "function_tool_run_review_required",
        ),
    )
    return FunctionToolPresetProjection(
        **asdict(base),
        function_tool_bindings=tuple(
            FunctionToolSelectionProjection(
                **{
                    key: binding[key]
                    for key in (
                        "binding_id",
                        "source_class",
                        "source_id",
                        "public_name",
                        "public_description",
                        "ordinal",
                        "provider_id",
                        "projection_id",
                        "remote_tool_id",
                    )
                },
                # Historical connection identity is a target, not authority.
                # Listing intent never recreates a live catalog handle.
                catalog_operation_id=None,
                connection_id=connection_ids.get(binding["binding_id"]),
                **tool_selection_metadata(
                    binding,
                    include_renewal=renewable is None or binding["binding_id"] in renewable,
                ),
                risk_class=binding["effective_policy"]["risk_floor"],
                effect_class=binding["effective_policy"]["effect_floor"],
                data_egress_class=binding["effective_policy"]["data_egress_floor"],
            )
            for binding in result.function_tool_bindings
        ),
        function_tool_binding_set_digest=result.function_tool_binding_set_digest,
    )


@contextmanager
def _endpoint_errors():
    try:
        yield
    except FunctionToolPresetConnectionReviewRequired:
        raise SequentialAgentRunCompositionPresetEndpointConnectionReviewRequired(
            "connection_tools_review_required"
        ) from None
    except FunctionToolPresetConflict:
        raise SequentialAgentRunCompositionPresetEndpointConflict(
            "function_tool_preset_conflict"
        ) from None
    except FunctionToolPresetNotFound:
        raise SequentialAgentRunCompositionPresetEndpointNotFound(
            "function_tool_preset_not_found"
        ) from None
    except FunctionToolPresetOutcomeUnknown:
        raise SequentialAgentRunCompositionPresetEndpointOutcomeUnknown(
            "function_tool_preset_outcome_unknown"
        ) from None
    except FunctionToolPresetUnavailable:
        raise SequentialAgentRunCompositionPresetEndpointUnavailable(
            "function_tool_preset_unavailable"
        ) from None
    except FunctionToolPresetError:
        raise SequentialAgentRunCompositionPresetEndpointRejected(
            "function_tool_preset_rejected"
        ) from None
