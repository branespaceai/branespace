from typing import Protocol

from branespace.kernel.domain.agents.runs.managed_execution import (
    OriginAttemptCustody,
    OriginAttemptPreparation,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class OriginAttemptStore(Protocol):
    def get(self, custody_id: str, *, local_principal_id: str) -> OriginAttemptCustody | None: ...

    def find_attempt(
        self, preparation: OriginAttemptPreparation, *, local_principal_id: str
    ) -> OriginAttemptCustody | None: ...

    def find_operation(
        self, operation_id: str, *, local_principal_id: str
    ) -> OriginAttemptCustody | None: ...

    def list_unresolved(self, *, local_principal_id: str) -> tuple[OriginAttemptCustody, ...]: ...

    def require_new_work(
        self, preparation: OriginAttemptPreparation, *, local_principal_id: str
    ) -> None: ...

    def create(self, custody: OriginAttemptCustody, *, scope: TransactionScope) -> None: ...

    def update(
        self, custody: OriginAttemptCustody, *, expected_revision: int, scope: TransactionScope
    ) -> None: ...


class OriginCustodyDispositionOwner(Protocol):
    """Trusted app verifies a remote settlement receipt or local operator decision.

    A caller-selected state string or an origin abort is not settlement proof.
    The owner must bind its independently authenticated evidence to this exact
    assignment/attempt. No raw service response is persisted by the registry.
    """

    def require_disposition(
        self, custody: OriginAttemptCustody, *, disposition: str, scope: TransactionScope
    ) -> None: ...
