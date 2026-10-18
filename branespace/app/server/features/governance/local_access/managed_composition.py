"""Optional managed client composition; offline personal startup needs no issuer library."""

from dataclasses import dataclass, field
from importlib.util import find_spec


@dataclass(slots=True)
class LocalManagedServices:
    contexts: object | None
    conversations: object | None
    sessions: object | None
    queue: object | None = None
    _closing: bool = field(default=False, init=False)
    _update_hold: object | None = field(default=None, init=False, repr=False)
    _update_holds: list = field(default_factory=list, init=False, repr=False)
    _update_incomplete: bool = field(default=False, init=False)

    def pause_for_update(self) -> object:
        if self._closing or self._update_hold is not None:
            raise RuntimeError("Managed client update pause is unavailable.")
        owners = (self.queue, self.conversations, self.sessions)
        if self.contexts is not None:
            owners += self.contexts.update_owners()
        self._update_hold = hold = object()
        self._update_incomplete = True
        for owner in owners:
            if owner is not None:
                try:
                    child_hold = owner.pause_for_update()
                except Exception:
                    # Retain partial custody behind a non-ready handle so the
                    # coordinator can explicitly release it when postponing.
                    return hold
                self._update_holds.append((owner, child_hold))
        self._update_incomplete = False
        return hold

    def _require_update_hold(self, hold):
        if self._closing or hold is None or hold is not self._update_hold:
            raise RuntimeError("Managed client update pause is unavailable.")

    def update_pause_settled(self, hold: object) -> bool:
        self._require_update_hold(hold)
        return not self._update_incomplete and all(
            owner.update_pause_settled(child) for owner, child in self._update_holds
        )

    def resume_after_update(self, hold: object) -> None:
        self._require_update_hold(hold)
        self._update_incomplete = True
        while self._update_holds:
            owner, child = self._update_holds[-1]
            owner.resume_after_update(child)
            self._update_holds.pop()
        self._update_hold = None
        self._update_incomplete = False

    async def close(self):
        self._closing = True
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
