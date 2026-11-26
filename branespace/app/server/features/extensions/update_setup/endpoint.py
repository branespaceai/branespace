from dataclasses import asdict

from branespace.app.services.agents.routing_profiles.reviews import RoutingProfileReviews
from branespace.app.services.agents.routing_profiles.service import RoutingProfiles
from branespace.app.services.extensions.management.update_setup.permission_contracts import (
    UpdatePermissionConflict,
    UpdatePermissionUnavailable,
)
from branespace.app.services.extensions.management.update_setup.permissions import (
    UpdateSetupPermissions,
)
from branespace.app.services.extensions.management.update_setup.service import UpdateSetupInspection
from branespace.kernel.domain.tools.agent.values.primitives import require_correlation_id
from branespace.surfaces.http.features.extensions.update_setup.contracts import (
    UpdateSetupPermissionConflict,
    UpdateSetupPermissionUnavailable,
    UpdateSetupUnavailable,
)


class AppUpdateSetupEndpoint:
    def __init__(
        self,
        *,
        inspection,
        presenter_registry,
        shell_origin,
        mounted_runtime,
        query_authorization=None,
    ):
        self._inspection = inspection
        self._registry, self._origin, self._mounted = (
            presenter_registry,
            shell_origin,
            mounted_runtime,
        )
        self._permissions = UpdateSetupPermissions(
            inspection=inspection,
            router_reviews=RoutingProfileReviews(
                RoutingProfiles(
                    home=inspection.home,
                    storage_provider=inspection.storage_provider,
                    plugin_source_roots=inspection.roots,
                    mounted_runtime=mounted_runtime,
                ),
                require_presenter=self._require_surface,
            ),
            query_authorization=query_authorization,
            require_surface=self._require_surface,
        )

    def _require_surface(
        self,
        authority_scope,
        shell_origin,
        presenter_session_id,
        mutation=False,
        _storage_session=None,
    ):
        if authority_scope != f"app_home:{self._inspection.home}" or (
            shell_origin != self._origin
            if mutation
            else shell_origin is not None and shell_origin != self._origin
        ):
            raise UpdateSetupUnavailable
        require_correlation_id(presenter_session_id)
        if (
            self._registry.resolve_active_successor(
                preliminary=True,
                storage_session=_storage_session,
                presenter_session_id=presenter_session_id,
                shell_origin=self._origin,
                actor_id="local.node.operator",
                authority_scope=authority_scope,
                host_generation_id=self._mounted.computer_resources.host_generation_id,
            )
            is None
        ):
            raise UpdateSetupUnavailable

    def review_permissions(
        self,
        *,
        authority_scope,
        shell_origin,
        presenter_session_id,
        include_routing_updates=False,
        **context,
    ):
        try:
            return self._permissions.review(
                surface=dict(
                    authority_scope=authority_scope,
                    shell_origin=shell_origin,
                    presenter_session_id=presenter_session_id,
                ),
                context=context,
                include_routing_updates=include_routing_updates,
            )
        except UpdatePermissionConflict:
            raise UpdateSetupPermissionConflict from None
        except Exception:
            raise UpdateSetupPermissionUnavailable from None

    def authorize_permissions(
        self, *, authority_scope, shell_origin, presenter_session_id, **command
    ):
        try:
            return self._permissions.authorize(
                surface=dict(
                    authority_scope=authority_scope,
                    shell_origin=shell_origin,
                    presenter_session_id=presenter_session_id,
                ),
                **command,
            )
        except UpdatePermissionConflict:
            raise UpdateSetupPermissionConflict from None
        except UpdatePermissionUnavailable:
            raise UpdateSetupPermissionUnavailable from None

    def inspect(self, *, authority_scope, shell_origin, presenter_session_id, **query):
        try:
            self._require_surface(authority_scope, shell_origin, presenter_session_id)
            for key in ("focus_session_id", "focus_turn_id"):
                if query.get(key) is not None:
                    require_correlation_id(query[key])
            result = self._inspection.inspect(
                **query,
                authority_scope=authority_scope,
                shell_origin=shell_origin,
                presenter_session_id=presenter_session_id,
            )
            self._require_surface(authority_scope, shell_origin, presenter_session_id)
            # Surface schema expects JSON arrays; no settings/grants/bearer material leaves this owner.
            value = asdict(result)
            value["items"] = [
                dict(
                    row,
                    reason_codes=list(row["reason_codes"]),
                    dependency_plugin_ids=list(row["dependency_plugin_ids"]),
                )
                for row in value["items"]
            ]
            return value
        except Exception:
            raise UpdateSetupUnavailable from None


def compose_update_setup(
    home, roots, mounted, presenters, origin, agent_endpoints, relevance, *, storage_provider
):
    owner = agent_endpoints["function_tool_preset_endpoint"].grants.permission_owner
    return AppUpdateSetupEndpoint(
        inspection=UpdateSetupInspection(
            storage_provider=storage_provider,
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted,
            function_tool_reviews=owner,
            maintenance_authorization=None
            if relevance is None
            else relevance.maintenance_authorization_ceremony,
            relevance_query=None if relevance is None else relevance.query_service,
        ),
        presenter_registry=presenters,
        shell_origin=origin,
        mounted_runtime=mounted,
        query_authorization=None if relevance is None else relevance.authorization_ceremony,
    )
