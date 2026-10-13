"""Compose the host's secret command service from explicit Core persistence."""

from branespace.app.services.governance.connections.lifecycle.onboarding import onboard_connection
from branespace.bootstrap.adapters.secrets.registry import default_secret_vault_registry
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.secrets import SecretVault

from .commands import delete_secret, store_secret, update_secret


class LocalSecretCommandService:
    """Application commands with required persistence and vault dependencies."""

    def __init__(self, *, storage_provider: ConversationStorageProvider, vault: SecretVault):
        if storage_provider is None or vault is None:
            raise TypeError("secret command composition requires storage and vault interfaces.")
        self._storage_provider = storage_provider
        self._vault = vault

    def store(self, **request):
        return store_secret(storage_provider=self._storage_provider, vault=self._vault, **request)

    def update(self, **request):
        return update_secret(storage_provider=self._storage_provider, vault=self._vault, **request)

    def delete(self, **request):
        return delete_secret(storage_provider=self._storage_provider, vault=self._vault, **request)

    def onboard_connection(self, **request):
        return onboard_connection(
            storage_provider=self._storage_provider, vault=self._vault, **request
        )


def compose_local_secret_commands(
    *,
    storage_provider: ConversationStorageProvider,
) -> LocalSecretCommandService:
    """Host composition owns the vault implementation; no storage selection occurs here."""
    return LocalSecretCommandService(
        storage_provider=storage_provider,
        vault=default_secret_vault_registry(),
    )
