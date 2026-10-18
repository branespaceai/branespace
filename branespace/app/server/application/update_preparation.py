"""Reversible server intake preparation for an exact native update operation.

A ready hold permits ordinary settled shutdown, never file replacement or DDL.
The native installation owner still needs complete shutdown and exclusive
application/storage custody. No browser route or update authority is added here.
"""

import asyncio
import math

from .lifespan import _run_async_to_settlement, _run_sync_to_settlement, _settle_task


class ServerUpdatePreparationUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("Server update preparation is unavailable.")


class ServerUpdatePreparation:
    def __init__(self, *, http, owners, lifecycle, memory, computer, settlement_wait_seconds=1.0):
        if (
            type(settlement_wait_seconds) is not float
            or not math.isfinite(settlement_wait_seconds)
            or settlement_wait_seconds < 0.0
        ):
            raise ValueError("Server update settlement wait is invalid.")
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

    def pause_for_update(self):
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
            self._http_hold = self._http.pause_for_update()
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
        if self._preparing is not None:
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

    def begin_shutdown(self):
        self._closed = True
        self._ready = False

    async def close(self):
        self.begin_shutdown()
        if self._preparing is not None:
            try:
                _, cancellation = await _settle_task(self._preparing)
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
    channels,
    relevance,
    managed,
    lifecycle,
    memory,
    computer,
):
    owner = ServerUpdatePreparation(
        http=http,
        owners=(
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
    )
    lifespan.update_preparation = owner
    return owner
