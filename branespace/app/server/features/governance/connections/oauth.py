"""Compose the fixed local callback with the saved OAuth operation coordinator."""

from branespace.app.services.governance.authorizations.ceremony.callback import open_oauth_callback
from branespace.app.services.governance.authorizations.ceremony.exchange import (
    exchange_authorization_code,
)
from branespace.app.services.governance.authorizations.ceremony.web import (
    OAuthSetupPresenterUnavailable,
    OAuthWebSetup,
)
from branespace.app.services.governance.authorizations.lifecycle.commands import (
    inspect_oauth_authorization,
)
from branespace.app.services.governance.authorizations.lifecycle.disconnect import (
    disconnect_oauth_authorization,
)
from branespace.app.services.governance.authorizations.lifecycle.reconciliation import (
    reconcile_oauth_operation,
)
from branespace.app.services.governance.authorizations.registration.clients import (
    oauth_callback_uri,
)
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.services.commands import CommandPolicy
from branespace.surfaces.http.features.governance.connections.oauth_contracts import (
    OAuthEndpointPresenterUnavailable,
)

_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor("connection.authorization.oauth." + action, ("local.http",))
        for action in ("disconnect", "reconcile", "cancel")
    )
)


def compose_oauth_endpoint(home, roots, mounted, port, presenters, *, storage_provider):
    return AppOAuthCallbackEndpoint(
        storage_provider=storage_provider,
        app_home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted,
        core_port=port,
        presenter_registry=presenters,
    )


class AppOAuthCallbackEndpoint:
    def __init__(
        self,
        *,
        app_home,
        plugin_source_roots,
        mounted_runtime,
        core_port,
        storage_provider,
        presenter_registry=None,
    ):
        self._provider = connection_storage(storage_provider)
        self._home, self._roots = app_home, tuple(plugin_source_roots)
        self._mounted, self._port = mounted_runtime, core_port
        self._callback = oauth_callback_uri(core_port)
        self._authority = f"127.0.0.1:{core_port}".encode("ascii")
        self._setup = (
            None
            if presenter_registry is None
            else OAuthWebSetup(
                storage_provider=self._provider,
                home=app_home,
                plugin_source_roots=self._roots,
                mounted_runtime=mounted_runtime,
                core_port=core_port,
                presenter_registry=presenter_registry,
            )
        )

    def inspect_authorization(self, *, connection_id):
        return inspect_oauth_authorization(
            home=self._home, connection_id=connection_id, storage_provider=self._provider
        )

    def authorization_setup(self, *, action, connection_id, values, shell_origin):
        if self._setup is None:
            raise ValueError("oauth_setup_unavailable")
        methods = {
            "prepare": self._setup.prepare,
            "select": self._setup.select,
            "inspect": self._setup.inspect,
            "decide": self._setup.decide,
        }
        if action not in methods:
            raise ValueError("oauth_setup_unavailable")
        try:
            return methods[action](connection_id=connection_id, shell_origin=shell_origin, **values)
        except OAuthSetupPresenterUnavailable:
            raise OAuthEndpointPresenterUnavailable from None

    def close(self):
        if self._setup is not None:
            self._setup.close()

    def authorization_action(self, *, action, connection_id, values):
        _POLICY.require_allowed(
            CommandRequest(
                "connection.authorization.oauth." + action, "local.http", "local.node.operator"
            )
        )
        provider = self._provider
        if action == "disconnect":
            disconnect_oauth_authorization(
                home=self._home,
                connection_id=connection_id,
                expected_authorization=(
                    values["authorization_id"],
                    values["expected_authorization_revision"],
                    values["expected_lease_generation"],
                ),
                storage_provider=provider,
            )
        else:
            before = self.inspect_authorization(connection_id=connection_id)
            if before["operation_id"] != values["operation_id"] or (
                action == "cancel" and before["operation_stage"] != "pending_callback"
            ):
                raise ValueError("oauth_operation_changed")
            reconcile_oauth_operation(
                home=self._home,
                plugin_source_roots=self._roots,
                mounted_runtime=self._mounted,
                core_port=self._port,
                operation_id=values["operation_id"],
                storage_provider=provider,
            )
        return self.inspect_authorization(connection_id=connection_id)

    def consume_callback(self, *, query, scheme, authority):
        if scheme != "http" or authority != self._authority:
            return
        with open_oauth_callback(
            storage_provider=self._provider,
            home=self._home,
            plugin_source_roots=self._roots,
            mounted_runtime=self._mounted,
            core_port=self._port,
            query=query,
            callback_uri=self._callback,
        ) as (attempt, validated):
            if validated.admission.payload["response_kind"] == "code":
                exchange_authorization_code(attempt, validated)
