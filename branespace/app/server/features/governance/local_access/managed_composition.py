"""Optional managed client composition; offline personal startup needs no issuer library."""

from dataclasses import dataclass
from importlib.util import find_spec


@dataclass(slots=True)
class LocalManagedServices:
    contexts: object | None
    conversations: object | None
    sessions: object | None
    queue: object | None = None

    async def close(self):
        # Retained effects settle before losing the authentication/session owner.
        # AppServerLifespan shields this complete sequence from cancellation.
        if self.queue is not None:
            await self.queue.close()
        if self.conversations is not None:
            await self.conversations.close()
        if self.sessions is not None:
            await self.sessions.close()
        if self.contexts is not None:
            await self.contexts.close()


def compose_local_managed_services(
    *, home, shell_origin, mounted_runtime, plugin_source_roots, vault, storage_provider
):
    if any(find_spec(name) is None for name in ("authlib", "joserfc", "httpx2")):
        return LocalManagedServices(None, None, None)

    from branespace.app.services.governance.identity.human_sessions import ManagedHumanSessions

    from .contexts import AppManagedContextEndpoint
    from .conversations import AppManagedConversationEndpoint
    from .queue import AppManagedQueueEndpoint

    sessions = ManagedHumanSessions(home=home, storage_provider=storage_provider)
    return LocalManagedServices(
        AppManagedContextEndpoint(
            home=home,
            shell_origin=shell_origin,
            sessions=sessions,
            storage_provider=storage_provider,
        ),
        AppManagedConversationEndpoint(
            home=home,
            shell_origin=shell_origin,
            sessions=sessions,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            storage_provider=storage_provider,
        ),
        sessions,
        AppManagedQueueEndpoint(
            home=home,
            storage_provider=storage_provider,
            shell_origin=shell_origin,
            sessions=sessions,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
        ),
    )
