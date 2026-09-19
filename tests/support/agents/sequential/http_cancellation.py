"""Fresh durable cancellation preflight doubles for ADR-123 HTTP tests."""

from __future__ import annotations

from threading import Lock

from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    SequentialHttpCancellationCommand,
    SequentialHttpCancellationDurablePreflightResult,
    SequentialHttpCancellationDurablePreflightState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpCancelIdempotencyInput,
)


class FakeSequentialHttpCancellationPreflightReader:
    """Return one configurable, freshly reconstructed content-free state."""

    def __init__(
        self,
        *,
        delegation_id: str,
        state: SequentialHttpCancellationDurablePreflightState = (
            SequentialHttpCancellationDurablePreflightState.LIVE_OWNER
        ),
    ) -> None:
        self._delegation_id = delegation_id
        self._state = state
        self._lock = Lock()
        self.read_count = 0

    def set_state(self, state: SequentialHttpCancellationDurablePreflightState) -> None:
        with self._lock:
            self._state = state

    def preflight_cancellation(
        self,
        command: SequentialHttpCancellationCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpCancellationDurablePreflightResult:
        with self._lock:
            self.read_count += 1
            state = self._state
        if state is SequentialHttpCancellationDurablePreflightState.UNAVAILABLE:
            return SequentialHttpCancellationDurablePreflightResult(state=state)
        return SequentialHttpCancellationDurablePreflightResult(
            state=state,
            idempotency_input=SequentialHttpCancelIdempotencyInput(
                {
                    "command_origin": "local.http",
                    "authority_scope": verified_authority_scope,
                    "job_id": command.job_id,
                    "run_id": command.run_id,
                    "delegation_id": self._delegation_id,
                    "expected_delegation_revision": command.expected_delegation_revision,
                }
            ),
        )


__all__ = ("FakeSequentialHttpCancellationPreflightReader",)
