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
    def require_ready(self) -> None: ...

    def get(self, failure_id: str) -> OperationalFailure | None: ...

    def get_active(self, problem_key: str) -> OperationalFailure | None: ...

    def latest(self, problem_key: str) -> OperationalFailure | None: ...

    def observation_receipt(self, receipt_id: str) -> OperationalFailure | None: ...

    def request(self, request_id: str) -> RecoveryRequest | None: ...

    def active_count(self) -> int: ...

    def list_active(
        self, *, limit: int = 50, after: str = ""
    ) -> tuple[OperationalFailure, ...]: ...

    def put(
        self,
        failure: OperationalFailure,
        *,
        event: Event,
        request: RecoveryRequest | None,
        receipt_id: str | None,
    ) -> None: ...
