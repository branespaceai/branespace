"""Fixed home and Shell origin; clients cannot select another local principal."""

import webbrowser

from branespace.app.runtime.storage.selection import close_selected_storage
from branespace.app.services.governance.identity.context_join import ManagedContextJoin
from branespace.app.services.governance.identity.contexts import (
    LocalManagedContextError,
    LocalManagedContextOutcomeUnknown,
    inspect_managed_contexts,
    leave_managed_context,
)
from branespace.app.services.governance.identity.human_sessions import ManagedHumanSessions
from branespace.app.services.governance.identity.settlement import ManagedUpdateCustody
from branespace.app.services.governance.identity.storage import capture_origin_storage
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.managed_identity import ManagedContextConfiguration
from branespace.surfaces.http.features.governance.managed_contexts.contracts import (
    ManagedContextEndpointError,
)


class AppManagedContextEndpoint:
    def __init__(
        self, *, home, shell_origin, opener=webbrowser.open, sessions=None, storage_provider=None
    ):
        self._home, self._origin = home, shell_origin
        self._closing = False
        self._updates = ManagedUpdateCustody(busy=lambda: False, closing=lambda: self._closing)
        self._storage_provider, self._owned_storage = capture_origin_storage(home, storage_provider)
        try:
            self._joins = ManagedContextJoin(
                home=home, opener=opener, storage_provider=self._storage_provider
            )
            self._owns_sessions = sessions is None
            self._sessions = (
                sessions
                if sessions is not None
                else ManagedHumanSessions(
                    home=home, opener=opener, storage_provider=self._storage_provider
                )
            )
        except BaseException as error:
            if self._owned_storage is not None:
                close_selected_storage(self._owned_storage, error=error)
            raise

    def update_owners(self):
        """Expose the lifecycle owners this endpoint owns to server composition."""
        owners = (self._updates, self._joins)
        return (*owners, self._sessions) if self._owns_sessions else owners

    def accepts_origin(self, origin):
        return self._origin is not None and origin == self._origin

    @staticmethod
    def _configuration(value):
        try:
            return ManagedContextConfiguration.from_payload(value)
        except TypeError, ValueError:
            raise ManagedContextEndpointError("invalid_configuration") from None

    def review(self, *, configuration):
        value = self._configuration(configuration)
        return {"configuration": value.payload(), "configuration_digest": value.digest}

    async def list_contexts(self):
        values = await self._updates.run_native(
            inspect_managed_contexts,
            home=self._home,
            storage_provider=self._storage_provider,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        return {"contexts": [value.payload() for value in values]}

    async def start(self, **values):
        if "configuration" in values:
            values["configuration"] = self._configuration(values["configuration"])
        return await self._joins.start(**values)

    def inspect(self, *, attempt_id):
        return self._joins.inspect(attempt_id=attempt_id)

    async def complete(self, *, attempt_id):
        return await self._joins.complete(attempt_id=attempt_id)

    async def cancel(self, *, attempt_id):
        return await self._joins.cancel(attempt_id=attempt_id)

    async def leave(self, *, context_id, expected_revision):
        # End pending and retained human credentials before changing custody.
        # A failed leave still requires explicit fresh sign-in.
        await self._sessions.sign_out(context_id=context_id)
        try:
            value = await self._updates.run_native(
                leave_managed_context,
                home=self._home,
                storage_provider=self._storage_provider,
                context_id=context_id,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        except LocalManagedContextOutcomeUnknown:
            raise ManagedContextEndpointError("outcome_unknown") from None
        except LocalManagedContextError:
            raise ManagedContextEndpointError from None
        return value.payload()

    async def session_start(self, **values):
        return await self._sessions.start(**values)

    async def session_state(self, *, context_id):
        return await self._sessions.state(context_id=context_id)

    async def session_end(self, *, context_id):
        return await self._sessions.sign_out(context_id=context_id)

    def session_inspect(self, *, attempt_id):
        return self._sessions.inspect(attempt_id=attempt_id)

    async def session_complete(self, *, attempt_id):
        return await self._sessions.complete(attempt_id=attempt_id)

    async def session_cancel(self, *, attempt_id):
        return await self._sessions.cancel(attempt_id=attempt_id)

    async def close(self):
        self._closing = True
        await self._joins.close()
        if self._owns_sessions:
            await self._sessions.close()
        await self._updates.close()
        if self._owned_storage is not None:
            self._owned_storage.close()
            self._owned_storage = None
