"""Reversible server intake preparation for an exact native update operation.

A ready hold permits ordinary settled shutdown, never file replacement or DDL.
The native installation owner still needs complete shutdown and exclusive
application/storage custody. No browser route or update authority is added here.
"""

import asyncio
import math
from dataclasses import dataclass
from uuid import UUID, uuid4

from branespace.app.runtime.web_shell.control import WebShellUpdateRequest, WebShellUpdateResult

from .lifespan import _run_async_to_settlement, _run_sync_to_settlement, _settle_task


class ServerUpdatePreparationUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Server update preparation is unavailable.")


@dataclass(slots=True)
class _NativeAttempt:
    request: WebShellUpdateRequest
    hold: object | None
    state: str = "preparing"
    cancel_requested: bool = False
    stop_requested: bool = False
    task: asyncio.Task | None = None


class ServerUpdatePreparation:
    def __init__(
        self,
        *,
        http,
        owners,
        lifecycle,
        memory,
        computer,
        settlement_wait_seconds=1.0,
        generation_id=None,
    ):
        if (
            type(settlement_wait_seconds) is not float
            or not math.isfinite(settlement_wait_seconds)
            or settlement_wait_seconds < 0.0
        ):
            raise ValueError("Server update settlement wait is invalid.")
        self.generation_id = str(uuid4()) if generation_id is None else generation_id
        if (
            type(self.generation_id) is not str
            or str(UUID(self.generation_id)) != self.generation_id
        ):
            raise ValueError("Server update generation is invalid.")
        self._native_attempts = {}
        self._native_stop_requester = None
        self._native_active_id = None
        self._settlement_wait_seconds = settlement_wait_seconds
        self._http = http
        self._owners = tuple(owner for owner in owners if owner is not None)
        self._lifecycle, self._memory, self._computer = lifecycle, memory, computer
        self._loop = None
        self._closed = False
        self._hold = None
        self._holds = []
        self._checks = []
        self._http_hold = self._memory_hold = self._lifecycle_hold = None
        self._incomplete = False
        self._ready = False
        self._preparing = None

    def start(self):
        if self._loop is not None or self._closed:
            raise ServerUpdatePreparationUnavailable()
        self._loop = asyncio.get_running_loop()

    def bind_native_stop_requester(self, requester):
        """Installed composition supplies one native planned-exit latch."""
        if (
            not callable(requester)
            or self._native_stop_requester is not None
            or self._hold is not None
            or self._closed
        ):
            raise ServerUpdatePreparationUnavailable()
        self._native_stop_requester = requester

    def _require_owner(self):
        if self._closed or asyncio.get_running_loop() is not self._loop:
            raise ServerUpdatePreparationUnavailable()

    def _require_hold(self, hold):
        self._require_owner()
        if hold is None or hold is not self._hold:
            raise ServerUpdatePreparationUnavailable()

    def _record_hold(self, owner, child, *, check=True):
        if child is None:
            raise ServerUpdatePreparationUnavailable()
        self._holds.append((owner, child))
        if check:
            self._checks.append((owner, child))

    def pause_for_update(self, *, current_response=False):
        """Return ownership before any await, including partial acquisition.

        The caller keeps this handle if preparation or release fails. A failed
        release remains non-ready and can be retried with the same handle.
        """
        self._require_owner()
        if self._hold is not None:
            raise ServerUpdatePreparationUnavailable()
        self._hold = hold = object()
        self._incomplete = True
        self._ready = False
        try:
            self._http_hold = (
                self._http.pause_for_update(current_response=True)
                if current_response
                else self._http.pause_for_update()
            )
            self._record_hold(self._http, self._http_hold)
            for owner in self._owners:
                self._record_hold(owner, owner.pause_for_update())
        except Exception:
            return hold
        self._incomplete = False
        return hold

    def _settled(self):
        return (
            not self._closed
            and not self._incomplete
            and all(owner.update_pause_settled(child) is True for owner, child in self._checks)
            and self._computer.has_active_work() is False
        )

    async def prepare_for_update(self, hold):
        """Seal idle owners; restore intake when busy or the observer cancels.

        An issued native probe remains owned until it returns, even after repeated
        cancellation. Shutdown wins over preparation and never reopens intake.
        """
        self._require_hold(hold)
        if self._preparing is not None or self._ready:
            raise ServerUpdatePreparationUnavailable()
        task = asyncio.create_task(self._prepare(), name="server-update-preparation")
        self._preparing = task
        ready, cancellation, failure = False, None, None
        try:
            ready, cancellation = await _settle_task(task)
        except BaseException as error:
            failure = error
        finally:
            self._preparing = None
        if failure is not None or cancellation is not None or not ready or self._closed:
            if not self._closed:
                self.resume_after_update(hold)
            if cancellation is not None:
                raise cancellation
            if isinstance(failure, asyncio.CancelledError):
                raise failure
            if failure is not None or self._closed:
                raise ServerUpdatePreparationUnavailable() from None
            return False
        self._ready = True
        return True

    async def _wait_settled(self, deadline):
        while not self._settled():
            remaining = deadline - self._loop.time()
            if self._closed or self._incomplete or remaining <= 0.0:
                return False
            await asyncio.sleep(min(0.02, remaining))
        return True

    async def _prepare(self):
        deadline = self._loop.time() + self._settlement_wait_seconds
        if not await self._wait_settled(deadline):
            return False
        if self._memory is not None:
            child, cancellation = await _run_async_to_settlement(
                self._memory.try_pause_for_update, task_name="server-update-memory-probe"
            )
            if child is not None:
                self._memory_hold = child
                self._record_hold(self._memory, child)
            if cancellation is not None:
                raise cancellation
            if child is None or not await self._wait_settled(deadline):
                return False
        child, cancellation = await _run_sync_to_settlement(
            self._lifecycle.try_pause_for_update, task_name="server-update-activity-probe"
        )
        if child is not None:
            self._lifecycle_hold = child
            self._record_hold(self._lifecycle, child, check=False)
        if cancellation is not None:
            raise cancellation
        if child is None or not await self._wait_settled(deadline):
            return False
        # No await between final checks and sealing. Existing observational
        # streams still belong to the ordinary HTTP drain before shutdown.
        if not self._http.seal_for_update(self._http_hold):
            return False
        if self._memory is not None and not self._memory.seal_for_update(self._memory_hold):
            return False
        return self._settled()

    def update_pause_settled(self, hold):
        self._require_hold(hold)
        return self._ready and self._lifecycle_hold is not None and self._settled()

    def resume_after_update(self, hold):
        self._require_hold(hold)
        active = self._native_attempts.get(self._native_active_id)
        if self._preparing is not None or (active is not None and active.stop_requested):
            raise ServerUpdatePreparationUnavailable()
        self._ready = False
        self._incomplete = True
        while self._holds:
            owner, child = self._holds[-1]
            owner.resume_after_update(child)
            self._holds.pop()
        self._checks.clear()
        self._http_hold = self._memory_hold = self._lifecycle_hold = None
        self._hold = None
        self._incomplete = False

    def reserve_current_response(self, stage):
        """Reserve idle preparation from the admitted HTTP worker, before acceptance.

        Only its own retained response is exempt from finite HTTP settlement. All
        work owners still pause, and native DDL requires subsequent child exit.
        """
        if self._loop is None or self._closed or not self._loop.is_running():
            raise ServerUpdatePreparationUnavailable()
        try:
            same_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            same_loop = False
        if same_loop:
            raise ServerUpdatePreparationUnavailable()
        operation = self._reserve_current_response(stage)
        try:
            future = asyncio.run_coroutine_threadsafe(operation, self._loop)
        except RuntimeError:
            operation.close()
            raise ServerUpdatePreparationUnavailable() from None
        # The owner bounds the idle probe. Losing the caller never abandons it.
        return future.result()

    async def _reserve_current_response(self, stage):
        hold = self.pause_for_update(current_response=True)
        if not await self.prepare_for_update(hold):
            return None
        if stage() is True:
            return hold
        self.resume_after_update(hold)
        return None

    def request_native_update(self, request):
        """Bridge only the protected native control thread to the owning loop.

        Timing out observation never cancels an accepted request or drops a hold.
        The caller reconciles the exact attempt with inspect_update.
        """
        if self._loop is None or self._loop.is_closed() or not self._loop.is_running():
            raise ServerUpdatePreparationUnavailable()
        try:
            same_loop = asyncio.get_running_loop() is self._loop
        except RuntimeError:
            same_loop = False
        if same_loop:
            raise ServerUpdatePreparationUnavailable()
        operation = self.native_update_request(request)
        try:
            future = asyncio.run_coroutine_threadsafe(operation, self._loop)
        except RuntimeError:
            operation.close()
            raise ServerUpdatePreparationUnavailable() from None
        return future.result(timeout=1.0)

    async def native_update_request(self, request):
        if type(request) is not WebShellUpdateRequest:
            raise ServerUpdatePreparationUnavailable()
        self._require_owner()
        unavailable = WebShellUpdateResult.for_request(
            request, generation_id=self.generation_id, state="unavailable"
        )
        if request.operation == "inspect_update" and not request.update_id:
            if self._native_active_id is None:
                return WebShellUpdateResult.for_request(
                    request, generation_id=self.generation_id, state="idle"
                )
            active = self._native_attempts[self._native_active_id]
            return self._native_result(request, active)
        if request.generation_id != self.generation_id:
            return unavailable
        attempt = self._native_attempts.get(request.update_id)
        if attempt is not None and attempt.request.selection_digest != request.selection_digest:
            return unavailable
        if request.operation == "prepare_update" and attempt is None:
            # Keep terminal receipts for this generation: old retries must not
            # reacquire a cancelled/postponed hold. Exhaustion admits no new work.
            if len(self._native_attempts) >= 32:
                return unavailable
            if self._native_active_id is not None or self._hold is not None:
                attempt = _NativeAttempt(request, None, state="postponed")
            else:
                attempt = _NativeAttempt(request, self.pause_for_update())
                self._native_active_id = request.update_id
                attempt.task = asyncio.create_task(
                    self._drive_native_update(attempt), name="native-update-preparation"
                )
            self._native_attempts[request.update_id] = attempt
        if attempt is None:
            return unavailable
        if request.operation == "stop_update":
            if attempt.stop_requested:
                return self._native_result(request, attempt)
            if attempt.state != "ready" or not self.update_pause_settled(attempt.hold):
                return unavailable
            if self._native_stop_requester is None:
                return unavailable
            # Once dispatched, cancellation cannot reopen intake while exit is
            # possible. An exception is uncertain, never proof of no effect.
            attempt.stop_requested = True
            attempt.state = "unavailable"
            accepted = self._native_stop_requester()
            if accepted is True:
                attempt.state = "stopping"
            else:
                if accepted is False:
                    attempt.stop_requested = False
                    attempt.state = "ready"
                return unavailable
        if request.operation == "cancel_update" and attempt.stop_requested:
            return unavailable
        if request.operation == "cancel_update" and attempt.state not in {"cancelled", "postponed"}:
            attempt.cancel_requested = True
            if attempt.task is not None and not attempt.task.done():
                # Do not cancel an unstarted task and lose its already acquired
                # hold. Its retained driver releases after issued work settles.
                attempt.state = "cancelling"
            else:
                self._cancel_native_update(attempt)
        return self._native_result(request, attempt)

    def _native_result(self, request, attempt):
        if attempt.state == "ready":
            try:
                ready = self.update_pause_settled(attempt.hold)
            except Exception:
                ready = False
            if not ready:
                attempt.state = "unavailable"
        return WebShellUpdateResult(
            request.request_id,
            request.operation,
            self.generation_id,
            attempt.request.update_id,
            attempt.request.selection_digest,
            attempt.state,
        )

    def _cancel_native_update(self, attempt):
        try:
            if self._hold is attempt.hold and self._hold is not None:
                self.resume_after_update(attempt.hold)
            elif self._hold is not None:
                raise ServerUpdatePreparationUnavailable()
        except Exception:
            attempt.state = "unavailable"
        else:
            attempt.state = "cancelled"
            self._native_active_id = None

    async def _drive_native_update(self, attempt):
        try:
            if attempt.cancel_requested:
                self._cancel_native_update(attempt)
                return
            ready = await self.prepare_for_update(attempt.hold)
            attempt.state = "ready" if ready else "postponed"
            if attempt.cancel_requested:
                self._cancel_native_update(attempt)
        except Exception, asyncio.CancelledError:
            # The result is a retained failure, never implicit replacement or
            # replay authority. Shutdown independently settles any issued probe.
            attempt.state = "unavailable"
        finally:
            if self._hold is None:
                self._native_active_id = None

    def begin_shutdown(self):
        self._closed = True
        self._ready = False

    async def close(self):
        self.begin_shutdown()
        active = self._native_attempts.get(self._native_active_id)
        task = active.task if active is not None and active.task is not None else self._preparing
        if task is not None:
            try:
                _, cancellation = await _settle_task(task)
            except Exception:
                # A failed, settled probe is not a failed shutdown. It grants
                # no update readiness and its child owners close normally.
                return
            if cancellation is not None:
                raise cancellation


def compose_server_update_preparation(
    *,
    http,
    lifespan,
    sessions,
    agent_worker,
    agent_work_polling,
    channels,
    relevance,
    managed,
    lifecycle,
    memory,
    computer,
    generation_id,
):
    owner = ServerUpdatePreparation(
        http=http,
        owners=(
            agent_work_polling,
            sessions["scheduler_endpoint"],
            channels,
            sessions["pending_input_endpoint"],
            agent_worker,
            managed,
            None if relevance is None else relevance.maintenance_runtime.worker,
            None if relevance is None else relevance.query_service,
        ),
        lifecycle=lifecycle,
        memory=memory,
        computer=computer,
        generation_id=generation_id,
    )
    lifespan.update_preparation = owner
    return owner
