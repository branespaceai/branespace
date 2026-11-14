from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.substrate.operational_failures import (
    OperationalFailure,
    RecoveryRequest,
)
from branespace.kernel.domain.substrate.status import StatusCheck


class StatusProbe(Protocol):
    def checks(self) -> tuple[StatusCheck, ...]: ...


class OperationalFailureStore(Protocol):
    def audit(self) -> None:
        """Explicit startup projection audit; never part of a status read."""
        ...

    def require_ready(self) -> None: ...

    def get(self, failure_id: str) -> OperationalFailure | None: ...

    def get_active(self, problem_key: str) -> OperationalFailure | None: ...

    def latest(self, problem_key: str) -> OperationalFailure | None: ...

    def observation_receipt(self, receipt_id: str) -> OperationalFailure | None: ...

    def request(self, request_id: str) -> RecoveryRequest | None: ...

    def active_count(self) -> int: ...

    def projection_revision(self) -> int:
        """Canonical event sequence for consistent read-only projection pages."""
        ...

    def list_active(
        self, *, limit: int = 50, after: str = ""
    ) -> tuple[OperationalFailure, ...]: ...

    def list_active_for_scope(
        self, *, operation: str, scope_id: str, plugin_id: str, limit: int = 128
    ) -> tuple[OperationalFailure, ...]: ...

    def history(self, failure_id: str, *, limit: int = 50, after: int = 0) -> tuple[Event, ...]: ...

    def put(
        self,
        failure: OperationalFailure,
        *,
        event: Event,
        request: RecoveryRequest | None,
        receipt_id: str | None,
    ) -> None: ...
