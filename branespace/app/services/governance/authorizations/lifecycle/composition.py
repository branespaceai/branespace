"""Local OAuth application services with storage supplied by startup composition."""

from branespace.app.services.extensions.runtime import (
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.governance.authorizations.registration import clients, selections
from branespace.app.services.governance.connections.lifecycle.storage import connection_storage
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from . import commands, disconnect, reconciliation


class LocalOAuthCommandService:
    def __init__(self, *, storage_provider: ConversationStorageProvider):
        self._storage = connection_storage(storage_provider)

    def mount_runtime(self, *, home, plugin_source_roots):
        return mount_plugin_runtime(
            home=home,
            source_roots=plugin_source_roots,
            loading_result=load_plugin_runtime_providers(
                home=home,
                plugin_source_roots=plugin_source_roots,
                storage_provider=self._storage,
            ),
        )

    def inspect_operation(self, **request):
        return commands.inspect_oauth_operation(storage_provider=self._storage, **request)

    def disconnect(self, **request):
        return disconnect.disconnect_oauth_authorization(storage_provider=self._storage, **request)

    def connect(self, **request):
        return commands.connect_from_controlling_terminal(storage_provider=self._storage, **request)

    def reconcile(self, **request):
        return reconciliation.reconcile_oauth_operation(storage_provider=self._storage, **request)

    def recover_tool_use(self, **request):
        return reconciliation.reconcile_stopped_tool_credential_use(
            storage_provider=self._storage, **request
        )

    def inspect_registration(self, **request):
        return clients.inspect_oauth_client_registration(storage_provider=self._storage, **request)

    def registration_commands(self, **context):
        return clients.OAuthClientRegistrationCommands(storage_provider=self._storage, **context)

    def inspect_selection(self, **request):
        return selections.inspect_oauth_registration_selection(
            storage_provider=self._storage, **request
        )

    def selection_commands(self, **context):
        return selections.OAuthClientRegistrationSelectionCommands(
            storage_provider=self._storage, **context
        )
