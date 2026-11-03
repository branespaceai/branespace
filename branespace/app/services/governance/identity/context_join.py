"""One transient, cancelable local context ceremony; only completion is durable."""

from __future__ import annotations

import asyncio
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from branespace.app.runtime.managed.client import ManagedClientError, ManagedMetadataClient
from branespace.app.runtime.managed.login import NativeManagedLogin
from branespace.app.services.governance.managed_access.config import ManagedAuthenticationError
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    LocalManagedContext,
    ManagedContextConfiguration,
)

from .contexts import (
    LocalManagedContextError,
    LocalManagedContextOutcomeUnknown,
    PreparedManagedContext,
    complete_managed_context,
    prepare_managed_context,
    service_configuration,
)
from .settlement import ManagedUpdateCustody, await_owned
from .storage import capture_origin_storage

_TERMINAL = frozenset({"completed", "cancelled", "failed", "outcome_unknown"})
_LIFETIME = 300
_MAX_RETAINED = 8


@dataclass(repr=False)
class _Attempt:
    attempt_id: str
    prepared: PreparedManagedContext
    deadline: float
    state: str = "checking"
    reason: str | None = None
    result: LocalManagedContext | None = None
    client: ManagedMetadataClient | None = None
    login: NativeManagedLogin | None = None
    task: asyncio.Task | None = None
    expiry: asyncio.TimerHandle | None = None
    settlement: asyncio.Task | None = None
    gate: asyncio.Lock = field(default_factory=asyncio.Lock)

    def view(self) -> dict:
        return {
            "attempt_id": self.attempt_id,
            "state": self.state,
            "reason": self.reason,
            "context": None if self.result is None else self.result.payload(),
        }


class ManagedContextJoin:
    """Bounded host lifetime; no auth tokens or callback URLs enter projections.

    A lost response is inspected by exact attempt ID, never automatically replayed.
    Cancellation before commit wins; cancellation after commit reports the saved
    context rather than pretending the transaction was rolled back.
    """

    def __init__(self, *, home: Path, opener=webbrowser.open, storage_provider=None) -> None:
        self._home, self._opener = home, opener
        self._attempts: dict[str, _Attempt] = {}
        self._gate = asyncio.Lock()
        self._closed = False
        self._closing: asyncio.Task | None = None
        self._updates = ManagedUpdateCustody(
            busy=self._update_is_busy,
            closing=lambda: self._closed or self._closing is not None,
        )
        self._storage_provider, self._owned_storage = capture_origin_storage(home, storage_provider)

    def pause_for_update(self) -> object:
        return self._updates.pause_for_update()

    def update_pause_settled(self, hold: object) -> bool:
        return self._updates.update_pause_settled(hold)

    def resume_after_update(self, hold: object) -> None:
        self._updates.resume_after_update(hold)

    def _update_is_busy(self):
        return self._gate.locked() or any(
            item.state not in _TERMINAL
            or item.login is not None
            or (item.task is not None and not item.task.done())
            or (item.settlement is not None and not item.settlement.done())
            for item in self._attempts.values()
        )

    async def start(
        self,
        *,
        attempt_id: str,
        action: str,
        configuration=None,
        context_id=None,
        expected_revision=None,
        configuration_digest: str,
    ) -> dict:
        try:
            if type(attempt_id) is not str or str(UUID(attempt_id)) != attempt_id:
                raise ValueError
        except ValueError:
            raise LocalManagedContextError("Context attempt identity is invalid.") from None
        if action == "join" and (
            not isinstance(configuration, ManagedContextConfiguration)
            or configuration.digest != configuration_digest
        ):
            raise LocalManagedContextError("Reviewed managed configuration changed.")
        async with self._gate:
            if self._closed:
                raise LocalManagedContextError("Managed context setup is unavailable.")
            old = self._attempts.get(attempt_id)
            if old is not None:
                if (
                    old.prepared.action != action
                    or old.prepared.configuration.digest != configuration_digest
                    or (
                        action == "rejoin"
                        and (
                            old.prepared.existing is None
                            or old.prepared.existing.context_id != context_id
                            or old.prepared.existing.revision != expected_revision
                        )
                    )
                ):
                    raise LocalManagedContextError("Context attempt changed.")
                return old.view()
            try:
                self._updates.require_new_work()
            except RuntimeError:
                raise LocalManagedContextError("Managed context setup is paused.") from None
            if any(
                item.state not in _TERMINAL or (item.task is not None and not item.task.done())
                for item in self._attempts.values()
            ):
                raise LocalManagedContextError("Another managed sign-in is already pending.")
            now = time.monotonic()
            self._attempts = {
                key: value for key, value in self._attempts.items() if value.deadline > now
            }
            if len(self._attempts) >= _MAX_RETAINED:
                raise LocalManagedContextError("Managed context setup capacity is unavailable.")
            prepared = await self._updates.run_native(
                prepare_managed_context,
                home=self._home,
                storage_provider=self._storage_provider,
                action=action,
                configuration=configuration,
                context_id=context_id,
                expected_revision=expected_revision,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            if prepared.configuration.digest != configuration_digest:
                raise LocalManagedContextError("Reviewed managed configuration changed.")
            attempt = _Attempt(attempt_id, prepared, now + _LIFETIME)
            self._attempts[attempt_id] = attempt
            attempt.task = asyncio.create_task(self._authenticate(attempt))
            attempt.expiry = asyncio.get_running_loop().call_later(
                max(0.0, attempt.deadline - time.monotonic()),
                lambda: asyncio.create_task(self.cancel(attempt_id=attempt_id)),
            )
            return attempt.view()

    def inspect(self, *, attempt_id: str) -> dict:
        return self._get(attempt_id).view()

    def _get(self, attempt_id: str) -> _Attempt:
        result = self._attempts.get(attempt_id)
        if result is None:
            raise LocalManagedContextError("Managed sign-in is unavailable; start a new attempt.")
        return result

    async def _authenticate(self, attempt: _Attempt) -> None:
        authenticated = False
        try:
            async with asyncio.timeout(_LIFETIME):
                configuration = service_configuration(attempt.prepared.configuration)
                client = ManagedMetadataClient(configuration)
                attempt.client = client
                await client.deployment()
                login = NativeManagedLogin(configuration.oidc)
                attempt.login = login
                # Bind the fixed local callback before scheduling browser work.
                login.__enter__()
                attempt.state = "signing_in"
                await self._updates.run_native(login.open_browser, self._opener)
                result = await self._updates.run_native(login.wait)
                attempt.client = ManagedMetadataClient(configuration, result)
                await attempt.client.profile()
                authenticated = True
        except asyncio.CancelledError:
            if attempt.state not in _TERMINAL:
                attempt.state, attempt.reason = "cancelled", "cancelled"
        except Exception:
            attempt.state, attempt.reason = "failed", "sign_in_unavailable"
        finally:
            if attempt.login is not None:
                await self._updates.run_native(attempt.login.close)
                attempt.login = None
            if authenticated and attempt.state not in _TERMINAL:
                attempt.state = "ready"
            else:
                self._forget(attempt)

    async def complete(self, *, attempt_id: str) -> dict:
        attempt = self._get(attempt_id)
        async with attempt.gate:
            if attempt.state in _TERMINAL:
                return attempt.view()
            if attempt.state == "ready":
                attempt.state = "completing"
                attempt.task = asyncio.create_task(self._complete(attempt))
            elif attempt.state != "completing":
                raise LocalManagedContextError("Managed sign-in is not ready.")
            task = attempt.task
        # A disconnected HTTP observer does not abandon transaction custody.
        await asyncio.shield(task)
        return attempt.view()

    async def _complete(self, attempt: _Attempt) -> None:
        try:
            if attempt.client is None or time.monotonic() >= attempt.deadline:
                raise LocalManagedContextError("Managed sign-in expired.")
            # Recheck current service membership and exact namespace immediately
            # before local publication, without holding the cancellation gate.
            profile = await attempt.client.profile()
            remote_scope = PrincipalScope(profile.principal_id, profile.private_space_id)
            async with attempt.gate:
                if attempt.state != "completing" or self._closed:
                    return
                if time.monotonic() >= attempt.deadline:
                    raise LocalManagedContextError("Managed sign-in expired.")
                attempt.result = await self._updates.run_native(
                    complete_managed_context,
                    home=self._home,
                    prepared=attempt.prepared,
                    remote_scope=remote_scope,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
                attempt.state = "completed"
        except asyncio.CancelledError:
            if attempt.state not in _TERMINAL:
                attempt.state, attempt.reason = "cancelled", "cancelled"
        except LocalManagedContextOutcomeUnknown:
            attempt.state, attempt.reason = "outcome_unknown", "inspect_contexts"
        except LocalManagedContextError, ManagedClientError, ManagedAuthenticationError:
            attempt.state, attempt.reason = "failed", "admission_unavailable"
        except Exception:
            attempt.state, attempt.reason = "failed", "admission_unavailable"
        finally:
            self._forget(attempt)

    @staticmethod
    def _forget(attempt: _Attempt) -> None:
        if attempt.client is not None:
            attempt.client.sign_out()
            attempt.client = None
        if attempt.expiry is not None:
            attempt.expiry.cancel()
            attempt.expiry = None

    async def cancel(self, *, attempt_id: str) -> dict:
        attempt = self._get(attempt_id)
        async with attempt.gate:
            if attempt.state in ("completed", "outcome_unknown"):
                return attempt.view()
            task = attempt.task
            if attempt.state not in _TERMINAL:
                attempt.state, attempt.reason = "cancelled", "cancelled"
                if task is not None:
                    task.cancel()
        if attempt.settlement is None:
            attempt.settlement = asyncio.create_task(self._settle_cancel(attempt))
        await await_owned(attempt.settlement)
        return attempt.view()

    async def _settle_cancel(self, attempt):
        if attempt.task is not None:
            await asyncio.gather(attempt.task, return_exceptions=True)
        if attempt.login is not None:
            raise LocalManagedContextError("Managed sign-in cleanup is incomplete.")
        self._forget(attempt)

    async def close(self) -> None:
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await await_owned(self._closing)

    async def _close(self) -> None:
        async with self._gate:
            self._closed = True
            attempts = tuple(self._attempts.values())
        for attempt in attempts:
            await self.cancel(attempt_id=attempt.attempt_id)
        await self._updates.close()
        if self._owned_storage is not None:
            self._owned_storage.close()
            self._owned_storage = None
