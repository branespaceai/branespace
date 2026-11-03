"""Memory-only human authentication for an already joined exact local context.

Joining records trust and custody, never a reusable bearer. Each lease checks
canonical local admission and current remote membership before use and before
disclosure. Sign-out stops new admission; it does not undo an admitted effect.
"""

from __future__ import annotations

import asyncio
import time
import webbrowser
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from branespace.app.runtime.managed.client import ManagedMetadataClient
from branespace.app.runtime.managed.login import NativeManagedLogin
from branespace.kernel.domain.governance.managed_identity import LocalManagedContext

from .contexts import read_active_context, service_configuration
from .session_arms import (
    MAX_QUEUE_ARMS,
    ManagedQueueArm,
    ManagedQueueBinding,
    ManagedQueueClaim,
)
from .settlement import ManagedUpdateCustody, await_owned
from .storage import capture_origin_storage, origin_identity_session

_TERMINAL = frozenset({"completed", "cancelled", "failed"})


class ManagedHumanSessionError(ValueError):
    def __init__(self):
        super().__init__("Managed human session is unavailable.")


@dataclass(frozen=True, repr=False)
class ManagedHumanLease:
    context: LocalManagedContext
    client: ManagedMetadataClient
    _proof: _LeaseProof


@dataclass(eq=False, repr=False)
class _Session:
    context: LocalManagedContext
    personal_identity: object
    client: ManagedMetadataClient
    expires_at: int
    expiry: asyncio.TimerHandle | None = None


@dataclass(eq=False, repr=False)
class _LeaseProof:
    owner: object
    session: _Session
    completed: bool = False
    consumed: bool = False


@dataclass(eq=False, repr=False)
class _ArmedQueue:
    arm: ManagedQueueArm
    session: _Session


@dataclass(repr=False)
class _Attempt:
    attempt_id: str
    context: LocalManagedContext
    personal_identity: object
    deadline: float
    state: str = "checking"
    task: asyncio.Task | None = None
    login: NativeManagedLogin | None = None
    session: _Session | None = None
    expiry: asyncio.TimerHandle | None = None
    settlement: asyncio.Task | None = None

    def view(self):
        return {
            "attempt_id": self.attempt_id,
            "context_id": self.context.context_id,
            "state": self.state,
        }


class ManagedHumanSessions:
    """One pending browser ceremony, at most eight authenticated contexts."""

    def __init__(self, *, home, opener=webbrowser.open, storage_provider=None):
        self._home, self._opener = home, opener
        self._sessions: dict[str, _Session] = {}
        self._attempts: dict[str, _Attempt] = {}
        self._gate = asyncio.Lock()
        self._closed = False
        self._closing: asyncio.Task | None = None
        self._updates = ManagedUpdateCustody(
            busy=self._update_is_busy,
            closing=lambda: self._closed or self._closing is not None,
        )
        self._queue_arms: dict[tuple[str, str], _ArmedQueue] = {}
        self._queue_claims: set[tuple[str, str]] = set()
        self._storage_provider, self._owned_storage = capture_origin_storage(home, storage_provider)

    def pause_for_update(self) -> object:
        return self._updates.pause_for_update()

    def update_pause_settled(self, hold: object) -> bool:
        return self._updates.update_pause_settled(hold)

    def resume_after_update(self, hold: object) -> None:
        self._updates.resume_after_update(hold)

    def _update_is_busy(self):
        return (
            bool(self._queue_claims)
            or self._gate.locked()
            or any(
                item.state not in _TERMINAL
                or item.login is not None
                or (item.task is not None and not item.task.done())
                or (item.settlement is not None and not item.settlement.done())
                for item in self._attempts.values()
            )
        )

    @staticmethod
    def _uuid(value):
        try:
            if str(UUID(value)) != value:
                raise ValueError
        except TypeError, ValueError, AttributeError:
            raise ManagedHumanSessionError from None

    def _capture(self, context_id, expected_revision):
        with origin_identity_session(self._storage_provider, readonly=True) as (
            session,
            local,
            history,
            _scope,
        ):
            context = session.managed_contexts.get(
                context_id, local_principal_id=local.principal_id
            )
            if (
                context is None
                or context.state != "active"
                or type(expected_revision) is not int
                or context.revision != expected_revision
            ):
                raise ManagedHumanSessionError
        return context, history

    def _read(self, context, identity):
        current = read_active_context(
            home=self._home,
            storage_provider=self._storage_provider,
            expected_history=identity,
            context_id=context.context_id,
            expected_revision=context.revision,
            expected_configuration_digest=context.configuration.digest,
            expected_remote_scope=context.remote_scope,
        )
        if current != context:
            raise ManagedHumanSessionError
        return current

    def _drop(self, context_id, expected=None):
        session = self._sessions.get(context_id)
        if session is not None and (expected is None or session is expected):
            self._sessions.pop(context_id)
            self._forget(session)

    def _forget(self, session):
        for key, retained in tuple(self._queue_arms.items()):
            if retained.session is session:
                self._queue_arms.pop(key)
        session.client.sign_out()
        if session.expiry is not None:
            session.expiry.cancel()
            session.expiry = None

    async def start(self, *, attempt_id, context_id, expected_revision):
        self._uuid(attempt_id)
        self._uuid(context_id)
        async with self._gate:
            if self._closed:
                raise ManagedHumanSessionError
            existing = self._attempts.get(attempt_id)
            if existing is not None:
                if (
                    existing.context.context_id != context_id
                    or existing.context.revision != expected_revision
                ):
                    raise ManagedHumanSessionError
                return existing.view()
            try:
                self._updates.require_new_work()
            except RuntimeError:
                raise ManagedHumanSessionError from None
            # Explicit replacement ends the previous session even when the new
            # authentication fails; no fallback to an earlier person's bearer.
            self._drop(context_id)
            if any(
                value.state not in _TERMINAL or (value.task is not None and not value.task.done())
                for value in self._attempts.values()
            ):
                raise ManagedHumanSessionError
            if len(self._sessions) >= 8:
                raise ManagedHumanSessionError
            if len(self._attempts) >= 8:
                self._attempts.pop(next(iter(self._attempts)))
            deadline = time.monotonic() + 300
            try:
                context, identity = await self._updates.run_native(
                    self._capture, context_id, expected_revision
                )
            except Exception:
                raise ManagedHumanSessionError from None
            attempt = _Attempt(attempt_id, context, identity, deadline)
            self._attempts[attempt_id] = attempt
            attempt.task = asyncio.create_task(self._authenticate(attempt))
            attempt.expiry = asyncio.get_running_loop().call_later(
                max(0, deadline - time.monotonic()),
                lambda: asyncio.create_task(self.cancel(attempt_id=attempt_id)),
            )
            return attempt.view()

    def _get(self, attempt_id):
        self._uuid(attempt_id)
        value = self._attempts.get(attempt_id)
        if value is None:
            raise ManagedHumanSessionError
        return value

    def inspect(self, *, attempt_id):
        return self._get(attempt_id).view()

    async def _authenticate(self, attempt):
        try:
            async with asyncio.timeout(max(0, attempt.deadline - time.monotonic())):
                configuration = service_configuration(attempt.context.configuration)
                await ManagedMetadataClient(configuration).deployment()
                login = NativeManagedLogin(configuration.oidc)
                attempt.login = login
                login.__enter__()
                attempt.state = "signing_in"
                await self._updates.run_native(login.open_browser, self._opener)
                result = await self._updates.run_native(login.wait)
                attempt.session = _Session(
                    attempt.context,
                    attempt.personal_identity,
                    ManagedMetadataClient(configuration, result),
                    result.access_token_expires_at,
                )
                await self._validate(attempt.session, retained=False)
        except asyncio.CancelledError:
            attempt.state = "cancelled"
        except Exception:
            attempt.state = "failed"
        finally:
            if attempt.login is not None:
                await self._updates.run_native(attempt.login.close)
                attempt.login = None
            if attempt.state not in _TERMINAL and not self._closed:
                attempt.state = "ready"
            elif attempt.session is not None:
                self._forget(attempt.session)
                attempt.session = None
            if attempt.state in _TERMINAL and attempt.expiry is not None:
                attempt.expiry.cancel()

    async def complete(self, *, attempt_id):
        attempt = self._get(attempt_id)
        async with self._gate:
            if attempt.state in _TERMINAL:
                return attempt.view()
            if attempt.state == "ready" and attempt.session is not None:
                attempt.state = "completing"
                attempt.task = asyncio.create_task(self._complete(attempt))
            elif attempt.state != "completing":
                raise ManagedHumanSessionError
            task = attempt.task
        await asyncio.shield(task)
        return attempt.view()

    async def _complete(self, attempt):
        session = attempt.session
        try:
            if session is None:
                raise ManagedHumanSessionError
            await self._validate(session, retained=False)
            async with self._gate:
                if (
                    self._closed
                    or attempt.state != "completing"
                    or time.monotonic() >= attempt.deadline
                    or time.time() >= session.expires_at
                ):
                    raise ManagedHumanSessionError
                self._sessions[attempt.context.context_id] = session
                session.expiry = asyncio.get_running_loop().call_later(
                    max(0, session.expires_at - time.time()),
                    self._drop,
                    attempt.context.context_id,
                    session,
                )
                attempt.session = None
                attempt.state = "completed"
                if attempt.expiry is not None:
                    attempt.expiry.cancel()
        except Exception, asyncio.CancelledError:
            # Cancellation/replacement can win during network checks; it must
            # not be overwritten by a late completion or keep its old bearer.
            if attempt.state not in _TERMINAL:
                attempt.state = "failed"
            if session is not None:
                self._forget(session)
            attempt.session = None

    @staticmethod
    def _cancel_locked(attempt):
        attempt.state = "cancelled"
        if attempt.expiry is not None:
            attempt.expiry.cancel()
        if attempt.task is not None:
            attempt.task.cancel()

    async def _settle_cancel(self, attempt):
        if attempt.settlement is None:
            attempt.settlement = asyncio.create_task(self._settle_attempt(attempt))
        await await_owned(attempt.settlement)

    async def _settle_attempt(self, attempt):
        if attempt.task is not None:
            await asyncio.gather(attempt.task, return_exceptions=True)
        if attempt.login is not None:
            raise ManagedHumanSessionError
        if attempt.session is not None:
            self._forget(attempt.session)
            attempt.session = None

    async def cancel(self, *, attempt_id):
        attempt = self._get(attempt_id)
        async with self._gate:
            if attempt.state == "completed":
                return attempt.view()
            if attempt.state not in _TERMINAL:
                self._cancel_locked(attempt)
        await self._settle_cancel(attempt)
        return attempt.view()

    async def sign_out(self, *, context_id):
        self._uuid(context_id)
        return await await_owned(asyncio.create_task(self._sign_out(context_id)))

    async def _sign_out(self, context_id):
        async with self._gate:
            self._drop(context_id)
            attempts = [
                value for value in self._attempts.values() if value.context.context_id == context_id
            ]
            for attempt in attempts:
                if attempt.state not in _TERMINAL:
                    self._cancel_locked(attempt)
        for attempt in attempts:
            await self._settle_cancel(attempt)
        return {"context_id": context_id, "state": "signed_out"}

    async def _validate(self, session, *, retained=True):
        if self._closed or time.time() >= session.expires_at:
            raise ManagedHumanSessionError
        context_id = session.context.context_id
        if retained and self._sessions.get(context_id) is not session:
            raise ManagedHumanSessionError
        await self._updates.run_native(self._read, session.context, session.personal_identity)
        profile = await session.client.profile()
        scope = session.context.remote_scope
        if (
            profile.principal_id != scope.principal_id
            or profile.private_space_id != scope.private_space_id
        ):
            raise ManagedHumanSessionError
        await self._updates.run_native(self._read, session.context, session.personal_identity)
        if (
            self._closed
            or time.time() >= session.expires_at
            or (retained and self._sessions.get(context_id) is not session)
        ):
            raise ManagedHumanSessionError

    @asynccontextmanager
    async def lease(self, context_id):
        self._uuid(context_id)
        if self._closed:
            raise ManagedHumanSessionError
        with self._updates.continuation():
            session = self._sessions.get(context_id)
            if session is None:
                raise ManagedHumanSessionError
            try:
                await self._validate(session)
            except Exception:
                self._drop(context_id, session)
                raise ManagedHumanSessionError from None
            proof = _LeaseProof(self, session)
            try:
                yield ManagedHumanLease(session.context, session.client, proof)
            except BaseException:
                # Preserve the original operation's outcome_unknown/cancellation;
                # an exceptional operation has no successful value to disclose.
                raise
            else:
                try:
                    await self._validate(session)
                    proof.completed = True
                except Exception:
                    self._drop(context_id, session)
                    raise ManagedHumanSessionError from None

    def _current_session(self, session):
        return (
            not self._closed
            and time.time() < session.expires_at
            and self._sessions.get(session.context.context_id) is session
        )

    async def arm_queue(self, lease, *, binding: ManagedQueueBinding):
        """Arm only after the exact Resume lease's successful disclosure check.

        This is the trusted application coordinator's seam, not independent
        proof that arbitrary metadata supplied by a caller came from Resume.
        """
        if (
            not isinstance(lease, ManagedHumanLease)
            or not isinstance(binding, ManagedQueueBinding)
            or not isinstance(lease._proof, _LeaseProof)
            or lease._proof.owner is not self
            or not lease._proof.completed
        ):
            raise ManagedHumanSessionError
        session = lease._proof.session
        if lease.context is not session.context or lease.client is not session.client:
            raise ManagedHumanSessionError
        try:
            await self._validate(session)
        except Exception:
            self._drop(session.context.context_id, session)
            raise ManagedHumanSessionError from None
        async with self._gate:
            if not self._current_session(session) or lease._proof.consumed:
                raise ManagedHumanSessionError
            key = (session.context.context_id, binding.conversation_id)
            previous = self._queue_arms.get(key)
            if previous is not None:
                if previous.arm.binding.control_revision > binding.control_revision:
                    raise ManagedHumanSessionError
                if previous.arm.binding.control_revision == binding.control_revision:
                    if previous.session is session and previous.arm.binding == binding:
                        lease._proof.consumed = True
                        return previous.arm
                    raise ManagedHumanSessionError
            elif len(self._queue_arms) >= MAX_QUEUE_ARMS:
                raise ManagedHumanSessionError
            arm = ManagedQueueArm(binding)
            self._queue_arms[key] = _ArmedQueue(arm, session)
            lease._proof.consumed = True
            return arm

    def _armed(self, arm):
        if not isinstance(arm, ManagedQueueArm):
            return None
        for key, retained in tuple(self._queue_arms.items()):
            if retained.arm is arm:
                if self._current_session(retained.session):
                    return key, retained
                self._drop(retained.session.context.context_id, retained.session)
                self._queue_arms.pop(key, None)
                return None
        return None

    def is_armed(self, arm):
        """A bounded local hint; claim still checks canonical and remote authority."""
        return self._armed(arm) is not None

    def disarm_queue(self, arm):
        retained = self._armed(arm)
        if retained is not None:
            self._queue_arms.pop(retained[0])

    def queue_state(self, *, context_id, conversation_id):
        """Expose local control state, never a session handle or reusable bearer."""
        self._uuid(context_id)
        self._uuid(conversation_id)
        key = (context_id, conversation_id)
        retained = self._queue_arms.get(key)
        armed = retained is not None and self.is_armed(retained.arm)
        return {
            "armed": armed,
            "promotion_in_flight": key in self._queue_claims,
            "control_revision": retained.arm.binding.control_revision if armed else None,
        }

    @asynccontextmanager
    async def claim_queue(self, arm):
        """Claim new admission only; accepted work keeps its separate custody.

        The caller immediately starts its owned, operation-specific acceptance
        request with the yielded client. Human authority never enters Engine.
        No exit-time login check can replace an accepted or unknown result.
        """
        found = self._armed(arm)
        if found is None:
            raise ManagedHumanSessionError
        key, retained = found
        session = retained.session
        try:
            await self._validate(session)
        except asyncio.CancelledError:
            self.disarm_queue(arm)
            raise
        except Exception:
            self._drop(session.context.context_id, session)
            raise ManagedHumanSessionError from None
        try:
            async with self._gate:
                if (
                    self._armed(arm) != (key, retained)
                    or key in self._queue_claims
                    or len(self._queue_claims) >= MAX_QUEUE_ARMS
                ):
                    raise ManagedHumanSessionError
                self._queue_claims.add(key)
        except asyncio.CancelledError:
            self.disarm_queue(arm)
            raise
        try:
            yield ManagedQueueClaim(session.context, session.client, arm.binding)
        except BaseException:
            self.disarm_queue(arm)
            raise
        finally:
            self._queue_claims.discard(key)

    async def state(self, *, context_id):
        self._uuid(context_id)
        try:
            async with self.lease(context_id):
                pass
        except ManagedHumanSessionError:
            return {"context_id": context_id, "state": "signed_out"}
        return {"context_id": context_id, "state": "signed_in"}

    async def close(self):
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await await_owned(self._closing)

    async def _close(self):
        async with self._gate:
            self._closed = True
            for context_id in tuple(self._sessions):
                self._drop(context_id)
            attempts = tuple(self._attempts.values())
            for attempt in attempts:
                if attempt.state not in _TERMINAL:
                    self._cancel_locked(attempt)
        # An earlier cancel may already be terminal while its listener is
        # still closing. Shutdown owns that settlement too.
        for attempt in attempts:
            await self._settle_cancel(attempt)
        await self._updates.close()
        if self._owned_storage is not None:
            self._owned_storage.close()
            self._owned_storage = None
