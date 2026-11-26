"""Local owner fences for a sealed query and its completed availability proof."""

from collections.abc import Callable
from contextlib import nullcontext

from branespace.app.services.extensions.management.settings.queries import (
    plugin_settings_snapshot_result,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection_in_session,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState

from ..maintenance.authorization import require_relevance_host_projection_maintenance_authorization
from .embedding_authority import require_embedding_grant
from .planner_facts import planner_configuration


def prepare_query_recovery_revalidation(
    *,
    resolver,
    sealed_route,
    selected,
    maintenance_scope,
    configuration=None,
) -> Callable[..., object] | None:
    """Capture local dependencies without planning or invoking a provider.

    Missing dependency evidence returns no guard. Callers must not treat that
    absence as proof of current query authority or incident recovery.
    """
    try:
        captured = _embedding_provider_state(
            resolver, selected.binding, configuration=configuration
        )
    except Exception:
        return None

    def require_current(*, prepare=None, selected_storage=None):
        # This existing facts reader examines inert source/runtime and settings
        # evidence. It does not select a target or resolve model metadata.
        with planner_configuration(resolver, selected_storage=selected_storage) as configuration:
            if (
                resolver._current_planner_facts(sealed_route, configuration=configuration)
                != selected.facts
                or _embedding_provider_state(
                    resolver, selected.binding, configuration=configuration
                )
                != captured
            ):
                raise ValueError("query recovery dependencies changed")
            require_relevance_host_projection_maintenance_authorization(
                authority_scope=maintenance_scope,
                storage=configuration.storage,
            )
            require_embedding_grant(
                caller_plugin_id=selected.facts.activated_provider.plugin_id,
                authority_scope=selected.authority_scope,
                binding_digest=selected.binding.digest,
                storage=resolver._storage,
                selected=configuration.storage,
            )
            prepared = None if prepare is None else prepare(configuration.storage)
        return prepared

    return require_current


def _embedding_provider_state(resolver, binding, *, configuration=None):
    with (
        planner_configuration(resolver) if configuration is None else nullcontext(configuration)
    ) as configuration:
        records, statuses = configuration.read_configuration((binding.provider_plugin_id,))
        settings = configuration.read_settings(binding.provider_plugin_id)
        connection = None
        if binding.connection_type_id is not None:
            runtime = resolver._mounted_runtime.loading_result_for_host(
                app_home=resolver._app_home, source_roots=resolver._plugin_source_roots
            )
            publication = None if runtime is None else runtime._publication_metadata
            if publication is None:
                raise ValueError("query recovery provider publication unavailable")
            candidates = publication.materialize_activation_candidates(
                connection_type_id=binding.connection_type_id,
            )
            discovery = publication.source_discovery(
                plugin_ids=tuple(item.plugin_id for item in candidates),
            )
            connection = resolve_global_default_connection_in_session(
                home=resolver._app_home,
                plugin_source_roots=resolver._plugin_source_roots,
                connection_type_id=binding.connection_type_id,
                storage_session=configuration.session,
                _source_discovery=discovery,
                _activation_candidates=candidates,
            )
            if not connection.available or connection.connection is None:
                raise ValueError("query recovery connection unavailable")
    matching = tuple(record for record in records if record.plugin_id == binding.provider_plugin_id)
    activation = statuses.get(binding.provider_plugin_id)
    if (
        len(matching) != 1
        or matching[0].state is not PluginLifecycleState.ENABLED
        or activation is None
        or not activation.activated
        or activation.version != matching[0].version
        or activation.manifest_digest != binding.provider_activated_manifest_digest
        or activation.runtime_artifact_revision != binding.provider_runtime_artifact_revision
    ):
        raise ValueError("query recovery provider evidence unavailable")
    # References remain private in this short-lived comparison. No credential
    # values are resolved, logged, or persisted as incident evidence.
    return (
        matching[0],
        activation,
        None if settings is None else plugin_settings_snapshot_result(settings),
        connection,
    )
