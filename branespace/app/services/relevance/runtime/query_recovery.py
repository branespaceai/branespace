"""Local owner fences for publishing a completed query's availability proof."""

from collections.abc import Callable

from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    get_plugin_settings,
)
from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState

from ..maintenance.authorization import require_relevance_host_projection_maintenance_authorization
from .embedding_authority import require_embedding_grant


def prepare_query_recovery_revalidation(
    *, resolver, sealed_route, selected, maintenance_scope
) -> Callable[[], None] | None:
    """Capture local dependencies without planning or invoking a provider.

    A missing observation only prevents automatic incident resolution. It does
    not change the query's authorization, invocation, or result validation.
    """
    try:
        captured = _embedding_provider_state(resolver, selected.binding)
    except Exception:
        return None

    def require_current() -> None:
        # This existing facts reader examines inert source/runtime and settings
        # evidence. It does not select a target or resolve model metadata.
        if (
            resolver._current_planner_facts(sealed_route) != selected.facts
            or _embedding_provider_state(resolver, selected.binding) != captured
        ):
            raise ValueError("query recovery dependencies changed")
        require_relevance_host_projection_maintenance_authorization(
            app_home=resolver._app_home,
            authority_scope=maintenance_scope,
        )
        require_embedding_grant(
            app_home=resolver._app_home,
            caller_plugin_id=selected.facts.activated_provider.plugin_id,
            authority_scope=selected.authority_scope,
            binding_digest=selected.binding.digest,
        )

    return require_current


def _embedding_provider_state(resolver, binding):
    home = resolver._app_home
    records, lifecycle_error = lifecycle_records_for_home(home)
    statuses, activation_error = activation_statuses_for_home(home)
    matching = tuple(record for record in records if record.plugin_id == binding.provider_plugin_id)
    activation = statuses.get(binding.provider_plugin_id)
    if (
        lifecycle_error is not None
        or activation_error is not None
        or len(matching) != 1
        or matching[0].state is not PluginLifecycleState.ENABLED
        or activation is None
        or not activation.activated
        or activation.version != matching[0].version
        or activation.manifest_digest != binding.provider_activated_manifest_digest
        or activation.runtime_artifact_revision != binding.provider_runtime_artifact_revision
    ):
        raise ValueError("query recovery provider evidence unavailable")
    try:
        settings = get_plugin_settings(home=home, plugin_id=binding.provider_plugin_id).snapshot
    except PluginSettingsNotFoundError:
        settings = None
    connection = None
    if binding.connection_type_id is not None:
        connection = resolve_global_default_connection(
            home=home,
            plugin_source_roots=resolver._plugin_source_roots,
            connection_type_id=binding.connection_type_id,
        )
        if not connection.available or connection.connection is None:
            raise ValueError("query recovery connection unavailable")
    # References remain private in this short-lived comparison. No credential
    # values are resolved, logged, or persisted as incident evidence.
    return matching[0], activation, settings, connection
